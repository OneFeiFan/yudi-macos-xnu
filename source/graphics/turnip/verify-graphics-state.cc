#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>

enum chip { A6XX, A7XX };
enum VkResult { VK_SUCCESS, VK_ERROR_UNKNOWN, VK_ERROR_OUT_OF_HOST_MEMORY };
enum VkPipelineBindPoint { VK_PIPELINE_BIND_POINT_GRAPHICS, VK_PIPELINE_BIND_POINT_COMPUTE };
enum tu_cs_mode { TU_CS_MODE_GROW, TU_CS_MODE_EXTERNAL };

constexpr unsigned MAX_SETS = 8;
constexpr unsigned CP_NOP = 0x10;
constexpr unsigned CP_SET_DRAW_STATE = 0x43;
constexpr unsigned TU_DRAW_STATE_DESC_SETS = 13;
constexpr unsigned TU_CMD_DIRTY_DRAW_STATE = 1;
constexpr unsigned REG_GFX_BASE = 0xa800;
constexpr unsigned REG_CS_BASE = 0xa900;
constexpr unsigned REG_HLSQ_BASE = 0x9300;
constexpr unsigned REG_HLSQ_CS_BASE = 0x9400;
constexpr unsigned REG_UPDATE = 0xa9bb;
constexpr uint32_t SENTINEL = 0xcccccccc;

enum class tu_darwin_gpu_access { nominal_read_only, private_grow };
struct tu_bo { tu_darwin_gpu_access darwin_gpu_access; };
struct tu_bo_array { unsigned bo_count; tu_bo **bos; };
struct tu_device {
   struct info { int reserved_set_idx; } *physical_device;
};
struct tu_draw_state { uint64_t iova; uint16_t size; bool writeable; };
struct tu_cs {
   tu_device *device;
   tu_cs_mode mode;
   uint32_t *cur;
   uint32_t *start;
   uint32_t *end;
   uint32_t *reserved_end;
   uint64_t external_iova;
   bool writeable;
   void *pkt;
   tu_bo_array read_only;
   VkResult status;
};
struct tu_descriptor_state {
   unsigned max_sets_bound;
   unsigned max_dynamic_offset_size;
   uint64_t set_iova[MAX_SETS];
};

enum mesa_shader_stage : uint32_t {
   MESA_SHADER_VERTEX, MESA_SHADER_TESS_CTRL, MESA_SHADER_TESS_EVAL,
   MESA_SHADER_GEOMETRY, MESA_SHADER_FRAGMENT, MESA_SHADER_COMPUTE,
};
enum { IR3_PUSH_CONSTS_SHARED, IR3_PUSH_CONSTS_SHARED_PREAMBLE };
struct tu_push_constant_range { unsigned type, lo_dwords, dwords; };
struct fixture_const_state { bool inline_data; tu_push_constant_range push_consts; };
struct ir3_const_state {};
struct tu_program_descriptor_linkage {
   fixture_const_state tu_const_state;
   ir3_const_state const_state;
   unsigned constlen;
};
struct tu_variant { ir3_const_state *const_state; unsigned constlen; };
struct tu_shader { fixture_const_state const_state; tu_variant *variant; };


struct tu_cmd_buffer {
   struct error_state { VkResult result; } vk;
   tu_device *device;
   tu_cs cs, draw_cs, sub_cs;
   tu_descriptor_state bindings;
   struct {
      tu_draw_state desc_sets;
      unsigned dirty;
      struct {
         tu_push_constant_range shared_consts;
         tu_program_descriptor_linkage link[5];
      } program;
      tu_shader *shaders[6];
   } state;
   uint32_t push_constants[64];
};

static bool negotiated;
static bool fail_grow_reserve;
static bool fail_external_reserve;
static bool omit_update;
static uint32_t *grow_rollover_base;
static uint64_t grow_rollover_iova;
static unsigned marker_count;

static bool tu_darwin_private_commands_enabled() { return negotiated; }
static void vk_command_buffer_set_error(tu_cmd_buffer::error_state *vk, VkResult result) {
   vk->result = result;
}
static tu_descriptor_state *tu_get_descriptors_state(tu_cmd_buffer *cmd, VkPipelineBindPoint) {
   return &cmd->bindings;
}

static VkResult tu_cs_reserve_space(tu_cs *cs, unsigned count) {
   if (cs->mode == TU_CS_MODE_GROW && fail_grow_reserve)
      return cs->status = VK_ERROR_OUT_OF_HOST_MEMORY;
   if (cs->mode == TU_CS_MODE_EXTERNAL && fail_external_reserve)
      return cs->status = VK_ERROR_OUT_OF_HOST_MEMORY;
   if (cs->mode == TU_CS_MODE_GROW && grow_rollover_base && cs->cur + count > cs->end) {
      cs->start = cs->cur = grow_rollover_base;
      cs->end = grow_rollover_base + 128;
      cs->external_iova = grow_rollover_iova;
   }
   assert(cs->cur + count <= cs->end);
   cs->reserved_end = cs->cur + count;
   return cs->status;
}
static VkResult tu_cs_get_status(const tu_cs *cs) { return cs->status; }
static uint64_t tu_cs_get_cur_iova(const tu_cs *cs) {
   return cs->external_iova + (cs->cur - cs->start) * sizeof(uint32_t);
}
static void tu_cs_init_external(tu_cs *state, tu_device *device,
                                uint32_t *start, uint32_t *end,
                                uint64_t iova, bool writeable) {
   *state = {device, TU_CS_MODE_EXTERNAL, start, start, end, start,
             iova, writeable, nullptr, {}, VK_SUCCESS};
}
static tu_draw_state tu_cs_draw_state(tu_cs *parent, tu_cs *state, unsigned count) {
   const uint64_t iova = tu_cs_get_cur_iova(parent);
   tu_cs_init_external(state, parent->device, parent->cur, parent->cur + count, iova, false);
   state->reserved_end = state->end;
   parent->cur += count;
   return {iova, static_cast<uint16_t>(count), false};
}
static uint32_t parity(uint32_t value) { return !__builtin_parity(value); }
static uint32_t pm4_pkt7_hdr(uint8_t opcode, uint16_t count) {
   return 0x70000000u | count | (parity(count) << 15) | (opcode << 16) |
          (parity(opcode) << 23);
}
static uint32_t pm4_pkt4_hdr(uint16_t reg, uint16_t count) {
   return 0x40000000u | count | (parity(count) << 7) | (reg << 8) |
          (parity(reg) << 27);
}
static void tu_cs_emit(tu_cs *cs, uint32_t value) {
   assert(cs->cur < cs->reserved_end);
   *cs->cur++ = value;
}
static void tu_cs_emit_pkt4(tu_cs *cs, uint16_t reg, uint16_t count) {
   if (cs->mode == TU_CS_MODE_GROW)
      assert(tu_cs_reserve_space(cs, count + 1) == VK_SUCCESS);
   tu_cs_emit(cs, pm4_pkt4_hdr(reg, count));
}
static void tu_cs_emit_pkt7(tu_cs *cs, uint8_t opcode, uint16_t count) {
   if (cs->mode == TU_CS_MODE_GROW)
      assert(tu_cs_reserve_space(cs, count + 1) == VK_SUCCESS);
   tu_cs_emit(cs, pm4_pkt7_hdr(opcode, count));
}
static void tu_cs_emit_array(tu_cs *cs, const uint32_t *data, unsigned count) {
   for (unsigned i = 0; i < count; ++i)
      tu_cs_emit(cs, data[i]);
}
static void tu_cs_emit_qw(tu_cs *cs, uint64_t value) {
   tu_cs_emit(cs, value);
   tu_cs_emit(cs, value >> 32);
}
static void tu_cs_emit_draw_state(tu_cs *cs, unsigned id, tu_draw_state state) {
   tu_cs_emit(cs, (id << 24) | state.size);
   tu_cs_emit_qw(cs, state.iova);
}
struct register_word { unsigned reg; unsigned value; };
template <chip CHIP>
static register_word __SP_GFX_BINDLESS_BASE_DESCRIPTOR(unsigned index, register_word) {
   return {REG_GFX_BASE + index * 2, 0};
}
template <chip CHIP>
static register_word __SP_CS_BINDLESS_BASE_DESCRIPTOR(unsigned index, register_word) {
   return {REG_CS_BASE + index * 2, 0};
}
static unsigned REG_A6XX_HLSQ_BINDLESS_BASE(unsigned index) { return REG_HLSQ_BASE + index * 2; }
static unsigned REG_A6XX_HLSQ_CS_BINDLESS_BASE(unsigned index) { return REG_HLSQ_CS_BASE + index * 2; }
struct update_control { int cs_bindless, gfx_bindless; };
static register_word update_register(chip, update_control control) {
   return {REG_UPDATE, static_cast<uint32_t>(control.cs_bindless | (control.gfx_bindless << 16))};
}
#define SP_UPDATE_CNTL(CHIP, ...) update_register(CHIP, update_control { __VA_ARGS__ })
static void tu_cs_emit_regs(tu_cs *cs, register_word word) {
   if (omit_update)
      return;
   tu_cs_emit_pkt4(cs, word.reg, 1);
   tu_cs_emit(cs, word.value);
}


static VkResult tu_cs_begin_sub_stream(tu_cs *parent, unsigned dwords, tu_cs *cs) {
   assert(parent->cur + dwords <= parent->end);
   tu_cs_init_external(cs, parent->device, parent->cur, parent->cur + dwords,
                       tu_cs_get_cur_iova(parent), false);
   cs->reserved_end = cs->end;
   return VK_SUCCESS;
}
static tu_draw_state tu_cs_end_draw_state(tu_cs *parent, tu_cs *cs) {
   parent->cur = cs->cur;
   return {cs->external_iova, static_cast<uint16_t>(cs->cur - cs->start), false};
}
static register_word SP_SHARED_CONSTANT_GFX_REG(chip, unsigned index) {
   return {0xab40 + index, 0};
}
static unsigned reserve_extra;
static unsigned tu6_const_size(tu_cmd_buffer *cmd, const tu_push_constant_range *shared, bool compute) {
   unsigned size = shared->dwords ? shared->dwords +
      (shared->type == IR3_PUSH_CONSTS_SHARED ? 4 : 1) : 0;
   if (!compute && cmd->state.program.link[MESA_SHADER_VERTEX].tu_const_state.inline_data)
      size += 8;
   return size + reserve_extra;
}
static void tu6_emit_shared_consts(tu_cs *cs, const tu_push_constant_range *shared,
                                   uint32_t *constants, bool) {
   if (shared->dwords) {
      tu_cs_emit_pkt7(cs, 0x30, shared->dwords + 3);
      tu_cs_emit(cs, 0);
      tu_cs_emit_qw(cs, 0);
      tu_cs_emit_array(cs, constants + shared->lo_dwords, shared->dwords);
   }
}
static void tu6_emit_per_stage_push_consts(tu_cs *, const fixture_const_state *,
                                         const ir3_const_state *, mesa_shader_stage,
                                         uint32_t *) {}
static void tu_emit_bindless_base_addresses(tu_cs *, const fixture_const_state *,
                                           const ir3_const_state *, mesa_shader_stage,
                                           tu_descriptor_state *) {}
static void tu_emit_inline_ubo(tu_cs *cs, const fixture_const_state *state, const ir3_const_state *,
                              unsigned, mesa_shader_stage, tu_descriptor_state *) {
   if (state->inline_data) {
      tu_cs_emit_pkt7(cs, CP_NOP, 3);
      const auto iova = tu_cs_get_cur_iova(cs);
      tu_cs_emit(cs, 0xaaaaaaaa);
      tu_cs_emit(cs, 0xbbbbbbbb);
      tu_cs_emit(cs, 0);
      tu_cs_emit_pkt7(cs, 0x30, 3);
      tu_cs_emit_qw(cs, iova);
      tu_cs_emit(cs, 2);
   }
}


#define TU_HAS_DARWIN
constexpr unsigned OS_LOG_DEFAULT = 0;
static unsigned const_marker_count;
static void os_log(unsigned, const char *msg, unsigned) {
   if (std::strstr(msg, "GRAPHICS_CONSTANT")) ++const_marker_count;
   else ++marker_count;
}
static unsigned p_atomic_read(const uint32_t *state) { return __atomic_load_n(state, __ATOMIC_RELAXED); }
static unsigned p_atomic_cmpxchg(uint32_t *state, unsigned before, unsigned after) {
   return __sync_val_compare_and_swap(state, before, after);
}
#include "descriptor-candidate.inc"
#include "descriptor-oem.inc"

struct test_case {
   std::array<uint32_t, 128> draw_words, aux_words, sub_words, compute_words;
   tu_device::info physical{MAX_SETS - 1};
   tu_device device{&physical};
   tu_bo backing{tu_darwin_gpu_access::private_grow};
   tu_bo *bo{&backing};
   tu_cmd_buffer cmd{};

   test_case() {
      for (auto *array : {&draw_words, &aux_words, &sub_words, &compute_words})
         array->fill(SENTINEL);
      cmd.device = &device;
      initialize(cmd.draw_cs, draw_words, 0x3300010000);
      initialize(cmd.sub_cs, sub_words, 0x4400010000);
      initialize(cmd.cs, compute_words, 0x5500010000);
      for (unsigned i = 0; i < MAX_SETS; ++i)
         cmd.bindings.set_iova[i] = 0xd00000000ull + i * 8192;
   }

   void initialize(tu_cs &cs, std::array<uint32_t, 128> &words, uint64_t iova) {
      cs = {&device, TU_CS_MODE_GROW, words.data(), words.data(),
            words.data() + words.size(), words.data(), iova, false, nullptr,
            {1, &bo}, VK_SUCCESS};
   }
};

template <chip CHIP>
static unsigned compare_cases() {
   unsigned cases = 0;
   for (unsigned bound : {0u, 1u, MAX_SETS}) {
      for (unsigned dynamic : {0u, 1u}) {
         for (unsigned dirty : {0u, TU_CMD_DIRTY_DRAW_STATE}) {
            test_case reference, candidate;
            for (test_case *test : {&reference, &candidate}) {
               test->cmd.bindings.max_sets_bound = bound;
               test->cmd.bindings.max_dynamic_offset_size = dynamic;
               test->cmd.state.dirty = dirty;
            }
            negotiated = true;
            tu6_emit_descriptor_sets_baseline<CHIP>(
               &reference.cmd, VK_PIPELINE_BIND_POINT_GRAPHICS);
            tu6_emit_descriptor_sets<CHIP>(&candidate.cmd, VK_PIPELINE_BIND_POINT_GRAPHICS);
            const auto old_state = reference.cmd.state.desc_sets;
            const auto new_state = candidate.cmd.state.desc_sets;
            assert(candidate.cmd.vk.result == VK_SUCCESS);
            assert(new_state.size == old_state.size && !new_state.writeable);
            assert(!std::memcmp(reference.sub_words.data(), &candidate.draw_words[1],
                                new_state.size * sizeof(uint32_t)));
            assert(candidate.cmd.sub_cs.cur == candidate.sub_words.data());
            assert(candidate.draw_words[0] == pm4_pkt7_hdr(CP_NOP, new_state.size));
            assert(new_state.iova == candidate.cmd.draw_cs.external_iova + sizeof(uint32_t));
            const auto *after = candidate.cmd.draw_cs.cur;
            const unsigned packet = new_state.size + 1;
            if (dirty) {
               assert(after == &candidate.draw_words[packet]);
            } else {
               assert(after == &candidate.draw_words[packet + 4]);
               assert(candidate.draw_words[packet] == reference.draw_words[0]);
               assert(candidate.draw_words[packet + 1] == reference.draw_words[1]);
               assert((candidate.draw_words[packet + 2] |
                       (uint64_t(candidate.draw_words[packet + 3]) << 32)) == new_state.iova);
            }
            ++cases;
         }
      }
   }
   return cases;
}


static void graphics_constants_cases() {
   negotiated = true;
   test_case reference, candidate;
   for (auto *test : {&reference, &candidate}) {
      test->cmd.state.program.shared_consts = {IR3_PUSH_CONSTS_SHARED_PREAMBLE, 0, 20};
      for (unsigned i = 0; i < 20; ++i)
         test->cmd.push_constants[i] = (i << 8) | 0xff;
   }
   const auto original = tu_emit_consts_baseline<A7XX>(&reference.cmd, false);
   const auto next = tu_emit_consts<A7XX>(&candidate.cmd, false);
   assert(original.size == 21 && next.size == 21);
   assert(reference.sub_words[0] == 0x48ab4094);
   assert(candidate.draw_words[0] == pm4_pkt7_hdr(CP_NOP, 21));
   assert(candidate.draw_words[1] == 0x48ab4094);
   assert(!std::memcmp(reference.sub_words.data(), candidate.draw_words.data() + 1, 84));
   assert(candidate.cmd.sub_cs.cur == candidate.sub_words.data());
   assert(next.iova == candidate.cmd.draw_cs.external_iova + sizeof(uint32_t));
   assert(candidate.cmd.draw_cs.cur == candidate.draw_words.data() + 22);

   test_case nested;
   nested.cmd.state.program.shared_consts = {IR3_PUSH_CONSTS_SHARED_PREAMBLE, 0, 4};
   nested.cmd.state.program.link[MESA_SHADER_VERTEX].tu_const_state.inline_data = true;
   reserve_extra = 2;
   const auto with_data = tu_emit_consts<A7XX>(&nested.cmd, false);
   reserve_extra = 0;
   assert(with_data.size == 13);
   assert(nested.draw_words[0] == pm4_pkt7_hdr(CP_NOP, 13));
   assert(nested.draw_words[6] == pm4_pkt7_hdr(CP_NOP, 3));
   const uint64_t stored_iova = nested.draw_words[11] | (uint64_t(nested.draw_words[12]) << 32);
   assert(stored_iova == with_data.iova + 6 * sizeof(uint32_t));
   assert(nested.draw_words[7] == 0xaaaaaaaa && nested.draw_words[8] == 0xbbbbbbbb);
   assert(nested.draw_words[14] == SENTINEL && nested.cmd.draw_cs.cur == &nested.draw_words[14]);

   for (unsigned mode = 0; mode < 3; ++mode) {
      test_case fallback;
      const bool compute = mode == 2;
      ir3_const_state fake_ir;
      tu_variant variant{&fake_ir, 0};
      tu_shader shader{{false, {IR3_PUSH_CONSTS_SHARED_PREAMBLE, 0, 20}}, &variant};
      fallback.cmd.state.shaders[MESA_SHADER_COMPUTE] = &shader;
      fallback.cmd.state.program.shared_consts = {IR3_PUSH_CONSTS_SHARED_PREAMBLE, 0, 20};
      negotiated = mode != 0;
      if (mode == 1)
         fallback.backing.darwin_gpu_access = tu_darwin_gpu_access::nominal_read_only;
      const auto result = tu_emit_consts<A7XX>(&fallback.cmd, compute);
      assert(result.iova == fallback.cmd.sub_cs.external_iova && result.size == 21);
      assert(fallback.sub_words[0] == 0x48ab4094);
      assert(fallback.cmd.draw_cs.cur == fallback.draw_words.data());
   }

   negotiated = true;
   for (unsigned mode = 0; mode < 2; ++mode) {
      test_case failure;
      failure.cmd.state.program.shared_consts = {IR3_PUSH_CONSTS_SHARED_PREAMBLE, 0, 20};
      fail_grow_reserve = mode == 0;
      fail_external_reserve = mode == 1;
      const auto result = tu_emit_consts<A7XX>(&failure.cmd, false);
      assert(!result.iova && !result.size && failure.cmd.vk.result != VK_SUCCESS);
      assert(failure.cmd.draw_cs.cur == failure.draw_words.data());
      assert(failure.draw_words[0] == SENTINEL);
   }
   fail_grow_reserve = fail_external_reserve = false;

   test_case rollover;
   rollover.cmd.state.program.shared_consts = {IR3_PUSH_CONSTS_SHARED_PREAMBLE, 0, 20};
   rollover.cmd.draw_cs.cur = rollover.draw_words.data() + 127;
   grow_rollover_base = rollover.aux_words.data();
   grow_rollover_iova = 0x9900010000;
   const auto moved = tu_emit_consts<A7XX>(&rollover.cmd, false);
   assert(rollover.draw_words[127] == SENTINEL);
   assert(moved.iova == grow_rollover_iova + 4 && moved.size == 21);
   assert(rollover.aux_words[0] == pm4_pkt7_hdr(CP_NOP, 21));
   assert(rollover.aux_words[1] == 0x48ab4094);

   test_case capped;
   struct tu_cs external{};
   bool private_state = true;
   assert(tu_begin_private_graphics_state(&capped.cmd, 0x4000, &external, &private_state)
          == VK_SUCCESS);
   assert(!private_state && capped.cmd.draw_cs.cur == capped.draw_words.data());
   assert(const_marker_count == 1);
   std::printf("PASS 84-byte graphics constant state, inline IOVA, short reserve, "
               "three legacy/compute cases, two failures, rollover and packet count cap\n");
}


int main() {
   const unsigned cases = compare_cases<A6XX>() + compare_cases<A7XX>();
   assert(marker_count == 1);

   for (int mode = 0; mode < 3; ++mode) {
      test_case reference, candidate;
      reference.cmd.bindings.max_sets_bound = candidate.cmd.bindings.max_sets_bound = 4;
      bool compute = mode == 2;
      negotiated = mode != 0;
      if (mode == 1)
         candidate.backing.darwin_gpu_access = tu_darwin_gpu_access::nominal_read_only;
      auto point = compute ? VK_PIPELINE_BIND_POINT_COMPUTE : VK_PIPELINE_BIND_POINT_GRAPHICS;
      tu6_emit_descriptor_sets_baseline<A7XX>(&reference.cmd, point);
      tu6_emit_descriptor_sets<A7XX>(&candidate.cmd, point);
      assert(candidate.draw_words == reference.draw_words);
      assert(candidate.sub_words == reference.sub_words);
      assert(candidate.compute_words == reference.compute_words);
      assert(candidate.cmd.state.desc_sets.iova == reference.cmd.state.desc_sets.iova);
   }

   negotiated = true;
   for (int mode = 0; mode < 3; ++mode) {
      test_case failed;
      failed.cmd.state.desc_sets = {0xd0000000u, 3, false};
      fail_grow_reserve = mode == 0;
      fail_external_reserve = mode == 1;
      omit_update = mode == 2;
      tu6_emit_descriptor_sets<A7XX>(&failed.cmd, VK_PIPELINE_BIND_POINT_GRAPHICS);
      assert(failed.cmd.vk.result != VK_SUCCESS);
      assert(failed.cmd.draw_cs.cur == failed.draw_words.data());
      assert(failed.draw_words[0] == SENTINEL);
      assert(failed.cmd.state.desc_sets.iova == 0xd0000000u);
      assert(failed.cmd.sub_cs.cur == failed.sub_words.data());
   }
   fail_grow_reserve = fail_external_reserve = omit_update = false;

   test_case rollover;
   rollover.cmd.bindings.max_sets_bound = 4;
   rollover.cmd.draw_cs.cur = rollover.draw_words.data() + 127;
   grow_rollover_base = rollover.aux_words.data();
   grow_rollover_iova = 0x8800010000;
   tu6_emit_descriptor_sets<A7XX>(&rollover.cmd, VK_PIPELINE_BIND_POINT_GRAPHICS);
   assert(rollover.draw_words[127] == SENTINEL);
   const unsigned count = rollover.cmd.state.desc_sets.size;
   assert(rollover.cmd.state.desc_sets.iova == grow_rollover_iova + sizeof(uint32_t));
   assert(rollover.aux_words[0] == pm4_pkt7_hdr(CP_NOP, count));
   assert(rollover.aux_words[count + 1] == pm4_pkt7_hdr(CP_SET_DRAW_STATE, 3));
   assert(rollover.cmd.draw_cs.cur == rollover.aux_words.data() + count + 5);
   assert(marker_count == 1);

   std::printf("PASS %u byte-identical payload cases, 3 legacy/compute cases, "
               "3 failure cases, GROW rollover, and one process marker\n", cases);
   graphics_constants_cases();
}

