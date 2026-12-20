# SPDX-License-Identifier: GPL-3.0-or-later
# Native Metal offscreen companion to glmark2's grid scenes on arm64 macOS.
# Ruby drives the Objective-C API. Shaders and rasterization run on the GPU.
require 'fiddle'
include Fiddle
$stdout.sync = true
P = TYPE_VOIDP
U = TYPE_LONG_LONG
V = TYPE_VOID
OBJ = Handle.new('/usr/lib/libobjc.A.dylib')
METAL = Handle.new('/System/Library/Frameworks/Metal.framework/Metal')
CLS = Function.new(OBJ['objc_getClass'], [P], P)
SEL = Function.new(OBJ['sel_registerName'], [P], P)
MSG = OBJ['objc_msgSend']
W, H = 1280, 800
COUNT = 4
SELECTORS = Hash.new { |h, k| h[k] = SEL.call(k) }
CALLS = Hash.new { |h, k| h[k] = Function.new(MSG, [P,P]+k.drop(1), k.first) }

def call(obj, name, sig, *args)
  CALLS[sig].call(obj, SELECTORS[name], *args)
end
def get(obj, name)
  call(obj,name,[P])
end
def str(s)
  call(CLS.call('NSString'),'stringWithUTF8String:',[P,P],s)
end
def desc(o)
  o.null? ? 'nil' : get(get(o,'description'),'UTF8String').to_s
end
def checked(label, obj, err=nil)
  raise "#{label} failed #{err && desc(err.ptr)}" if obj.null?
  obj
end
def clock
  Process.clock_gettime(Process::CLOCK_MONOTONIC, :float_millisecond)
end
def grid
  # mesh.cpp Mesh::make_grid, row order and float rounding at each corner.
  v = []
  gap=(5.0-4.38)/31
  side=4.38/32
  32.times do |i|
    32.times do |j|
      x,y=[-2.5+i*(side+gap),2.5-j*(side+gap)].pack('f2').unpack('f2')
      a,b,c,d=[x,y,0],[x,y-side,0],[x+side,y,0],[x+side,y-side,0]
      v.concat([a,b,c,b,d,c])
    end
  end
  v.flatten.pack('f*')
end
def shader(cond,steps)
  # Use the upstream step snippets verbatim. Match OpenGL's lower-left origin.
  file = cond ? 'conditionals-step-conditional.all' : 'loop-step-loop.all'
  step = File.read(File.join(__dir__,file))
  body = lambda { |n| cond ? step*n : step.sub('$NLOOPS$',n.to_s) }
  <<~MSL
  #include <metal_stdlib>
  using namespace metal;
  struct O { float4 p [[position]]; float4 dummy; };
  vertex O grid_vs(const device packed_float3 *v [[buffer(0)]],
                   constant float4 &r [[buffer(1)]],uint id [[vertex_id]]) {
    float3 position = float3(v[id]);
    float d = fract(position.x);
    #{body.call(1)}
    float2 pos = float2(position.x,position.y + 0.1 * d * fract(position.x));
    O o;
    o.p = float4((r.x*pos.x-r.y*pos.y)*r.z,(r.y*pos.x+r.x*pos.y)*r.w,4.0,5.0);
    o.dummy = float4(1.0);
    return o;
  }
  fragment float4 grid_fs(O in [[stage_in]]) {
    float2 FragCoord = float2(in.p.x,#{H}.0-in.p.y);
    float d = fract(FragCoord.x * FragCoord.y * 0.0001);
    #{body.call(steps)}
    return float4(d,d,d,1.0);
  }
  MSL
end

def pipeline(dev,cond,steps)
  error=Pointer.malloc(8,RUBY_FREE)
  error[0,8]=[0].pack('Q')
  lib=checked('MSL',call(dev,'newLibraryWithSource:options:error:',[P,P,P,P],
                         str(shader(cond,steps)),0,error),error)
  pd=get(get(CLS.call('MTLRenderPipelineDescriptor'),'alloc'),'init')
  %w[Vertex Fragment].zip(%w[grid_vs grid_fs]).each do |stage,fn|
    f=checked(fn,call(lib,'newFunctionWithName:',[P,P],str(fn)))
    call(pd,"set#{stage}Function:",[V,P],f)
    call(f,'release',[V])
  end
  color=call(get(pd,'colorAttachments'),'objectAtIndexedSubscript:',[P,U],0)
  call(color,'setPixelFormat:',[V,U],70) # MTLPixelFormatRGBA8Unorm
  pso=checked('pipeline',call(dev,'newRenderPipelineStateWithDescriptor:error:',[P,P,P],pd,error),error)
  [pd,lib].each { |o| call(o,'release',[V]) }
  pso
end

def targets(dev)
  td=call(CLS.call('MTLTextureDescriptor'),'texture2DDescriptorWithPixelFormat:width:height:mipmapped:',
          [P,U,U,U,TYPE_CHAR],70,W,H,0)
  call(td,'setUsage:',[V,U],4)
  call(td,'setStorageMode:',[V,U],0)
  Array.new(COUNT) do
    tex=checked('texture',call(dev,'newTextureWithDescriptor:',[P,P],td))
    rp=get(CLS.call('MTLRenderPassDescriptor'),'renderPassDescriptor')
    ca=call(get(rp,'colorAttachments'),'objectAtIndexedSubscript:',[P,U],0)
    call(ca,'setTexture:',[V,P],tex)
    # MTLClearColor is four homogeneous doubles on arm64. Match glClearColor(0,0,0,0).
    call(ca,'setClearColor:',[V]+[TYPE_DOUBLE]*4,0.0,0.0,0.0,0.0)
    call(ca,'setLoadAction:',[V,U],2)
    call(ca,'setStoreAction:',[V,U],1)
    [tex,rp]
  end
end
ROT=Array.new(600) do |n|
  a=n*Math::PI/300
  [Math.cos(a),Math.sin(a),Math.sqrt(3)*H/W,Math.sqrt(3)].pack('f4')
end
def batch(q,pso,vertices,targets,frame,size)
  pool=get(get(CLS.call('NSAutoreleasePool'),'alloc'),'init')
  cb=checked('buffer',get(q,'commandBuffer'))
  size.times do |i|
    e=checked('encoder',call(cb,'renderCommandEncoderWithDescriptor:',[P,P],targets[i][1]))
    call(e,'setRenderPipelineState:',[V,P],pso)
    call(e,'setVertexBuffer:offset:atIndex:',[V,P,U,U],vertices,0,0)
    call(e,'setVertexBytes:length:atIndex:',[V,P,U,U],ROT[(frame+i)%600],16,1)
    call(e,'drawPrimitives:vertexStart:vertexCount:',[V,U,U,U],3,0,6144)
    call(e,'endEncoding',[V])
  end
  call(cb,'commit',[V])
  submit=clock
  call(cb,'waitUntilCompleted',[V])
  finish=clock
  status=call(cb,'status',[U])
  raise "status #{status} #{desc(get(cb,'error'))}" unless status==4
  call(pool,'drain',[V])
  [submit,finish]
end
def pixels(targets)
  img=Pointer.malloc(W*H*4,RUBY_FREE)
  targets.each_with_index do |(tex,_rp),i|
    # arm64 passes MTLRegion (>16 bytes) indirectly.
    region=[0,0,0,W,H,1].pack('Q6')
    img[0,W*H*4]="\0"*(W*H*4)
    call(tex,'getBytes:bytesPerRow:fromRegion:mipmapLevel:',[V,P,U,P,U],img,W*4,region,0)
    data=img[0,W*H*4].unpack('L*')
    covered=data.count{|v| (v>>24)!=0}
    lit=data.count{|v| (v&255)>12}
    puts "CHECK slot=#{i} coverage=#{covered} lit=#{lit}"
    raise 'pixel validation' unless covered.between?(W*H/4,W*H*3/5) && lit>100
  end
end

def run
  pool=get(get(CLS.call('NSAutoreleasePool'),'alloc'),'init')
  dev=checked('MTLDevice',Function.new(METAL['MTLCreateSystemDefaultDevice'],[],P).call)
  name=desc(get(dev,'name'))
  puts "START pid=#{Process.pid} device=#{name} size=#{W}x#{H}"
  raise 'unexpected GPU' unless name.include?('Adreno')
  q=checked('queue',get(dev,'newCommandQueue'))
  data=grid
  v=checked('vertices',call(dev,'newBufferWithBytes:length:options:',[P,P,U,U],data,data.bytesize,0))
  rt=targets(dev)
  [['loop1',false,1],['loop64',false,64],['cond32',true,32]].each do |name,cond,steps|
    puts "SCENE #{name}"
    pso=pipeline(dev,cond,steps)
    batch(q,pso,v,rt,0,COUNT)
    pixels(rt)
    unless ARGV.include?('--check')
      [1,COUNT].each do |size|
        t=clock
        batch(q,pso,v,rt,0,size) while clock-t<1000
        start=last=clock
        frames=0
        submit_time=wait_time=0.0
        times=[]
        while last-start<5000
          before=clock
          submitted,finished=batch(q,pso,v,rt,frames,size)
          submit_time+=submitted-before
          wait_time+=finished-submitted
          frames+=size
          now=clock
          times << now-last
          last=now
        end
        elapsed=last-start
        times.sort!
        printf("RESULT %s batch=%d n=%d ms=%.2f fps=%.2f p50_batch=%.3f p95_batch=%.3f submit_ms=%.3f wait_ms=%.3f\n",
               name,size,frames,elapsed,frames*1000.0/elapsed,times[(times.size-1)/2],
               times[(times.size*0.95).ceil-1],submit_time/frames,wait_time/frames)
      end
    end
    call(pso,'release',[V])
  end
  ([v,q]+rt.map(&:first)).each { |o| call(o,'release',[V]) }
  call(pool,'drain',[V])
  puts 'DONE'
end
begin
  run
rescue StandardError => e
  puts "FAIL #{e.class} #{e.message.lines.first.to_s[0,135]} #{e.backtrace.first}"
  exit 1
end
