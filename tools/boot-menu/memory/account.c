// SPDX-License-Identifier: MIT
// One foreground sample. No allocations, file writes or retries for reclamation.
#define _GNU_SOURCE
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <linux/magic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <time.h>
#include <unistd.h>

#define BASE "/data/adb/yudi-macos/releases/kit-"
#define RENDERER "26dfee96b281e8ff9886947b6cea00989584f51255e2e18048df793430db4793"
#define M2V_BYTES 270733456
#define DEBUG_FIRST 27185986
#define DEBUG_END 261203680
#define BAD (-1LL)

static const char *const stages[] = {
    "enter","verified","storage","native","launch","wifi","host","budget","prepared","owned","returned",NULL
};
static const char *const fields[] = {
    "MemTotal","MemFree","MemAvailable","Buffers","Cached","Shmem","AnonPages",
    "Slab","SReclaimable","SUnreclaim","KernelStack","PageTables","Percpu",
    "Unevictable","Mapped","Dirty","Writeback","SwapCached","CmaTotal","CmaFree",
    "Active(file)","Inactive(file)","KReclaimable","SwapFree","SwapTotal",NULL
};

static int64_t boot_ms(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_BOOTTIME,&t)) return -1;
    return t.tv_sec*1000LL+t.tv_nsec/1000000;
}

static int64_t meminfo(bool print)
{
    int64_t val[sizeof(fields)/sizeof(*fields)];
    for (int i=0;fields[i];i++) val[i]=BAD;
    FILE *in=fopen("/proc/meminfo","re");
    if (in) {
        char line[192],key[48],extra;
        int64_t n;
        while (fgets(line,sizeof line,in)) {
            if (!strstr(line," kB") || sscanf(line,"%47[^:]: %" SCNd64 " kB %c",key,&n,&extra)!=2 || n<0) continue;
            for (int i=0;fields[i];i++) if (!strcmp(fields[i],key)) { val[i]=n; break; }
            if (!print && val[1]>=0) break;
        }
        fclose(in);
    }
    if (print) for (int i=0;fields[i];i++)
        printf(" %s=%" PRId64,fields[i],val[i]);
    return val[1];
}

static bool paired_name(const char *name)
{
    size_t n=sizeof(BASE)-1;
    return !strncmp(name,BASE,n) && strlen(name+n)==16 &&
           strspn(name+n,"0123456789abcdef")==16;
}

static int release_fd(const char *path)
{
    struct stat st;
    char real[PATH_MAX];
    if (!paired_name(path) || !realpath(path,real) || strcmp(path,real)) return -1;
    int fd=open(path,O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY);
    if (fd<0) return -1;
    if (fstat(fd,&st) || st.st_uid || (st.st_mode&0777)!=0700) {
        close(fd);
        return -1;
    }
    return fd;
}

static int member(int root,const char *dir,const char *file,struct stat *out)
{
    if (root<0) return -1;
    int flags=O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK;
    int parent=openat(root,dir,flags|O_DIRECTORY);
    if (parent<0) return -1;
    struct stat base,folder;
    int fd=-1;
    if (!fstat(root,&base) && !fstat(parent,&folder) && folder.st_dev==base.st_dev &&
        !folder.st_uid && !(folder.st_mode&0022))
        fd=openat(parent,file,flags);
    close(parent);
    if (fd<0) return -1;
    if (fstat(fd,out) || !S_ISREG(out->st_mode) || out->st_dev!=base.st_dev ||
        out->st_uid || (out->st_mode&0022) || out->st_nlink!=1 ||
        out->st_size<1 || out->st_size>512*1024*1024) {
        close(fd);
        return -1;
    }
    return fd;
}

static bool manifest(int root)
{
    // The lock owner has just verified every entry. Do not stream the DSO again.
    struct stat st;
    int fd=member(root,".","sha256.installed",&st);
    if (fd<0) return false;
    if (st.st_size>128*1024) { close(fd); return false; }
    FILE *f=fdopen(fd,"r");
    if (!f) { close(fd); return false; }
    char line[1024];
    int seen=0;
    while (fgets(line,sizeof line,f)) {
        if (!strchr(line,'\n')) { seen=-1; break; }
        if (!strstr(line,"  lib/libxnu_m2v.so\n")) continue;
        if (strcmp(line,RENDERER "  lib/libxnu_m2v.so\n")) { seen=-1; break; }
        ++seen;
    }
    bool ok=seen==1 && feof(f) && !ferror(f);
    fclose(f);
    return ok;
}

static bool paired_elf(int fd,const struct stat *st)
{
    // Pinned B13 renderer. These 6 contiguous .debug_* sections are not
    // mapped segments. Keep both .symtab and the adjacent string tables.
    static const uint8_t id[20]={
        0x0a,0xe2,0xfa,0x19,0xfe,0x5c,0x00,0x29,0xb1,0x58,
        0x70,0x59,0xbd,0xba,0xee,0x25,0xfe,0xc8,0x16,0x9f
    };
    struct { Elf64_Ehdr eh; Elf64_Phdr ph[8]; Elf64_Nhdr note; char name[4]; uint8_t id[20]; } hdr;
    if (st->st_size!=M2V_BYTES || pread(fd,&hdr,sizeof hdr,0)!=(ssize_t)sizeof hdr) return false;
    Elf64_Ehdr *e=&hdr.eh;
    if (memcmp(e->e_ident,ELFMAG,SELFMAG) || e->e_ident[EI_CLASS]!=ELFCLASS64 ||
        e->e_ident[EI_DATA]!=ELFDATA2LSB || e->e_machine!=EM_AARCH64 || e->e_type!=ET_DYN ||
        e->e_phoff!=sizeof *e || e->e_phnum!=8 || e->e_phentsize!=sizeof(Elf64_Phdr) ||
        e->e_shoff!=270731152 || e->e_shnum!=36 || hdr.note.n_type!=NT_GNU_BUILD_ID ||
        hdr.note.n_namesz!=4 || hdr.note.n_descsz!=sizeof id ||
        memcmp(hdr.name,"GNU",4) || memcmp(hdr.id,id,sizeof id)) return false;
    uint64_t end=0;
    for (int i=0;i<8;i++) {
        const Elf64_Phdr *p=&hdr.ph[i];
        if (p->p_offset>DEBUG_FIRST || p->p_filesz>DEBUG_FIRST-p->p_offset) return false;
        if (p->p_offset+p->p_filesz>end) end=p->p_offset+p->p_filesz;
    }
    return end==27185888;
}

static bool active_kit(const char *dir,int fd)
{
    struct statfs fs;
    char path[PATH_MAX],self[PATH_MAX];
    if (geteuid()!=0 || !access("/sys/module/xnu",F_OK) || errno!=ENOENT ||
        fstatfs(fd,&fs) || (fs.f_type!=EXT4_SUPER_MAGIC && fs.f_type!=F2FS_SUPER_MAGIC)) return false;
    int n=snprintf(path,sizeof path,"%s/bin/yudi-rec-mem",dir);
    if (n<=0 || n>=(int)sizeof path) return false;
    return readlink("/proc/self/exe",self,sizeof self)==n && !memcmp(path,self,n);
}

// mincore does not fault file pages in. The caller owns the inode. Keep the
// anonymous vector small even for the largest allowed library.
static int64_t resident(int fd,off_t start,off_t len,long page)
{
    if (fd<0 || len<=0) return BAD;
    void *p=mmap(NULL,len,PROT_NONE,MAP_PRIVATE,fd,start);
    if (p==MAP_FAILED) return BAD;
    unsigned char vec[4096];
    int64_t kib=0;
    for (off_t off=0;off<len;) {
        off_t take=page*(off_t)sizeof vec;
        if (take>len-off) take=len-off;
        if (mincore((char *)p+off,take,vec)) { kib=BAD; break; }
        for (off_t i=0;i<(take+page-1)/page;i++) if (vec[i]&1) kib+=page/1024;
        off+=take;
    }
    munmap(p,len);
    return kib;
}

int main(int argc,char **argv)
{
    if (argc<2 || argc>4) return 2;
    int i=0;
    while (stages[i] && strcmp(stages[i],argv[1])) ++i;
    bool trim=argc==4;
    if (!stages[i] || (trim && (strcmp(argv[1],"launch") || strcmp(argv[3],"--release-tail")))) return 2;
    int64_t t=boot_ms();
    printf("REC_MEM1 stage=%s format=YUDI_REC_MEM_ACCOUNT_V1 boot_ms=%" PRId64,argv[1],t);
    meminfo(true);
    long page=sysconf(_SC_PAGESIZE);
    int root=(argc>=3 && (page==4096 || page==16384 || page==65536))?release_fd(argv[2]):-1;
    int64_t all=BAD,kc=BAD,before=BAD,after=BAD,free_after=BAD;
    const char *result=trim?"unpaired":"off";
    int rc=0;
    if (root>=0) {
        struct stat st;
        int fd=member(root,"firmware","kc.bin",&st);
        if (fd>=0) { kc=resident(fd,0,st.st_size,page); close(fd); }
        fd=member(root,"lib","libxnu_m2v.so",&st);
        if (fd>=0) {
            all=resident(fd,0,st.st_size,page);
            if (manifest(root) && paired_elf(fd,&st)) {
                off_t low=(DEBUG_FIRST+page-1)/page*page;
                off_t len=DEBUG_END/page*page-low;
                before=resident(fd,low,len,page);
                if (trim && active_kit(argv[2],fd)) {
                    result=before<0?"unknown":"cold";
                    if (before>0) {
                        rc=posix_fadvise(fd,low,len,POSIX_FADV_DONTNEED);
                        result=rc?"error":"advised";
                        after=resident(fd,low,len,page);
                        free_after=meminfo(false);
                    }
                }
            }
            close(fd);
        }
        close(root);
    }
    printf(" page=%ld kc_kib=%" PRId64 " m2v_kib=%" PRId64 " debug_kib=%" PRId64
           " advice=%s rc=%d after_debug_kib=%" PRId64 " after_free_kib=%" PRId64
           " cost_ms=%" PRId64 "\n",page,kc,all,before,result,rc,after,free_after,boot_ms()-t);
    return 0;
}
