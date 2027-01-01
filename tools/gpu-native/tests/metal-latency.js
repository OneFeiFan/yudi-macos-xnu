// Run with osascript -l JavaScript. Each invocation is a new process.
// Recreate the same library, function and pipeline. No GPU command submission.
ObjC.import("Metal")
var device = $.MTLCreateSystemDefaultDevice()
var info = $.NSProcessInfo.processInfo
var source = "#include <metal_stdlib>\nusing namespace metal;\nkernel void yudiLuma(device const float4 *src [[buffer(0)]],device float *dst [[buffer(1)]],uint i [[thread_position_in_grid]]){dst[i]=dot(src[i].xyz,float3(0.2126,0.7152,0.0722));}"
function now() {return info.systemUptime * 1000}
function compileOne() {
    var err = Ref()
    var start = now()
    var lib = device.newLibraryWithSourceOptionsError(source, $.MTLCompileOptions.alloc.init, err)
    if (!lib || lib.isNil()) throw Error("library: " + ObjC.unwrap(err[0].localizedDescription))
    var library = now()
    var fn = lib.newFunctionWithName("yudiLuma")
    var stage = now()
    var state = device.newComputePipelineStateWithFunctionError(fn, err)
    if (!state || state.isNil()) throw Error("pipeline: " + ObjC.unwrap(err[0].localizedDescription))
    var finish = now()
    return [library-start, stage-library, finish-stage, finish-start].map(function(ms){return ms.toFixed(2)}).join(" ")
}

function archiveTest(mode) {
    var err = Ref()
    var loc = $.NSFileManager.defaultManager.currentDirectoryPath.stringByAppendingPathComponent("yudi.metallib")
    var url = $.NSURL.fileURLWithPath(loc)
    var opts = $.MTLBinaryArchiveDescriptor.alloc.init
    if (mode === "read") opts.url = url
    var t0 = now()
    var archive = device.newBinaryArchiveWithDescriptorError(opts,err)
    if (!archive || archive.isNil()) throw Error("opening archive: " + ObjC.unwrap(err[0].localizedDescription))
    var t1 = now()
    var desc = $.MTLComputePipelineDescriptor.alloc.init
    var lib = device.newLibraryWithSourceOptionsError(source,$.MTLCompileOptions.alloc.init,err)
    if (!lib || lib.isNil()) throw Error("library: " + ObjC.unwrap(err[0].localizedDescription))
    desc.computeFunction = lib.newFunctionWithName("yudiLuma")
    var t2 = now()
    if (mode === "write") {
        if (!archive.addComputePipelineFunctionsWithDescriptorError(desc,err))
            throw Error("adding: " + ObjC.unwrap(err[0].localizedDescription))
        if (!archive.serializeToURLError(url,err)) throw Error("saving: " + ObjC.unwrap(err[0].localizedDescription))
    } else {
        desc.binaryArchives = $([archive])
        // MTLPipelineOptionFailOnBinaryArchiveMiss, never substitute a normal compile.
        var state = device.newComputePipelineStateWithDescriptorOptionsReflectionError(desc,4,Ref(),err)
        if (!state || state.isNil()) throw Error("strict archive: " + ObjC.unwrap(err[0].localizedDescription))
    }
    var t3 = now()
    return [mode, info.processIdentifier, (t1-t0).toFixed(2), (t2-t1).toFixed(2), (t3-t2).toFixed(2)].join(" ")
}

function run(args) {
    if (args.length) {
        if (args.length !== 1 || ["read","write"].indexOf(args[0]) < 0) throw Error("expected read or write")
        return "YUDI_ARCHIVE mode pid open_ms library_fn_ms pipeline_ms\n" + archiveTest(args[0])
    }
    var samples = []
    for (var i=0; i<3; i++) samples.push(compileOne())
    return "YUDI_METAL " + info.processIdentifier + " library_ms function_ms pipeline_ms total_ms\n" + samples.join("\n")
}
