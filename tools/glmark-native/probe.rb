# SPDX-License-Identifier: GPL-3.0-or-later
require 'fiddle'
include Fiddle
$stdout.sync=true
def api(lib,name,args,result)
  Function.new(lib[name],args,result)
end
p_type=TYPE_VOIDP
i_type=TYPE_INT
gl=Handle.new('/System/Library/Frameworks/OpenGL.framework/OpenGL')
[true,false].each do |hardware|
  pix=Pointer.malloc(8)
  ctx=Pointer.malloc(8)
  attrs=([8,24,12,24]+(hardware ? [73] : [])+[0]).pack('i*')
  rc=api(gl,'CGLChoosePixelFormat',[p_type]*3,i_type).call(attrs,pix,Pointer.malloc(4))
  puts "YD_GLM CGL hardware_required=#{hardware} choose=#{rc}"
  next unless rc==0 && pix.ptr.to_i!=0
  rc=api(gl,'CGLCreateContext',[p_type]*3,i_type).call(pix.ptr,0,ctx)
  api(gl,'CGLReleasePixelFormat',[p_type],TYPE_VOID).call(pix.ptr)
  puts "YD_GLM create_context=#{rc}"
  next unless rc==0
  if api(gl,'CGLSetCurrentContext',[p_type],i_type).call(ctx.ptr)==0
    puts "YD_GLM OpenGL=#{api(gl,'glGetString',[i_type],p_type).call(0x1f01).to_s}"
    api(gl,'CGLSetCurrentContext',[p_type],i_type).call(0)
  end
  api(gl,'CGLReleaseContext',[p_type],TYPE_VOID).call(ctx.ptr)
  break
end
metal=Handle.new('/System/Library/Frameworks/Metal.framework/Metal')
objc=Handle.new('/usr/lib/libobjc.A.dylib')
dev=api(metal,'MTLCreateSystemDefaultDevice',[],p_type).call
abort 'YD_GLM no metal device' if dev.null?
send_obj=api(objc,'objc_msgSend',[p_type,p_type],p_type)
sel=api(objc,'sel_registerName',[p_type],p_type)
puts "YD_GLM Metal=#{send_obj.call(send_obj.call(dev,sel.call('name')),sel.call('UTF8String')).to_s}"
