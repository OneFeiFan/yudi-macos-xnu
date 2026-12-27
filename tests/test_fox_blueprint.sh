#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Compare the pinned Blueprint writers on a multi-shard graph, offline.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd -P)
fox=$(realpath -e "${1:?expected OrangeFox 16 tree}")
tool=$root/tools/boot-menu
rev=$(awk '$2=="build/blueprint"{print $1}' "$tool/fox16.refs")
[[ $rev =~ ^[0-9a-f]{40}$ ]]
mkdir -p "$root/out"
tmp=$(mktemp -d "$root/out/test-fox-bp-XXXXXXXX")
cleanup() {
    python3 -B - "$tmp" "$root/out" <<'PY'
from pathlib import Path
import shutil, sys
p = Path(sys.argv[1])
assert p.resolve() == p and p.parent == Path(sys.argv[2]).resolve() and p.name.startswith("test-fox-bp-")
shutil.rmtree(p)
PY
}
trap cleanup EXIT
mkdir "$tmp/src"
git -C "$fox/build/blueprint" archive "$rev" | tar xf - -C "$tmp/src"
bash "$tool/blueprint-lowmem.sh" "$tmp/src" "$tmp/new"
export GOWORK=off GOPROXY=off GOTOOLCHAIN=local GOCACHE="$tmp/cache" GOMAXPROCS=2 GOMEMLIMIT=768MiB
export GOROOT="$fox/prebuilts/go/linux-x86" CGO_ENABLED=0
go="$GOROOT/bin/go"
cd "$tmp/src"
cat > yudi_test.go <<'GO'
package blueprint
import (
    "bytes"
    "fmt"
    "io"
    "os"
    "strings"
    "testing"
)

type releaseHashes interface { ReleaseValidatedProviderHashes() uint64 }

func TestYudiGraph(t *testing.T) {
    var bp strings.Builder
    for i:=0; i<6000; i++ {
        fmt.Fprintf(&bp, "bar_module { name: \"m%05d\", outputs: [\"o%05d\"], order_only: [\"lib\"] }\n", i, i)
    }
    c:=bpSetup(t,bp.String())
    if _,e:=c.PrepareBuildActions(nil); len(e)!=0 { t.Fatal(e) }
    if e:=c.VerifyProvidersWereUnchanged(); e!=nil { t.Fatal(e) }
    dst:=os.Getenv("YUDI_WRITER_TEST")
    low,ok:=any(c).(releaseHashes)
    if ok != (dst=="../after") { t.Fatal("unexpected implementation") }
    if ok {
        n:=low.ReleaseValidatedProviderHashes()
        if n==0 { t.Fatal("no provider hashes released") }
        t.Logf("comparison storage released: %d bytes", n)
    }
    // The mock file writer returns zero on success. Use real shard files.
    c.SetSrcDir("")
    var root bytes.Buffer
    if err:=c.WriteBuildFile(&root,true,"test.ninja"); err!=nil { t.Fatal(err) }
    if err:=os.WriteFile(dst+"/root",root.Bytes(),0600); err!=nil { t.Fatal(err) }
    files:=GetNinjaShardFiles("test.ninja")
    if len(files)!=10 { t.Fatal(len(files)) }
    for _,name:=range files {
        f,err:=c.fs.Open(name)
        if err!=nil { t.Fatal(err) }
        data,err:=io.ReadAll(f)
        f.Close()
        if err!=nil || len(data)<128*1024 { t.Fatalf("incomplete shard %s %d %v",name,len(data),err) }
        if err=os.WriteFile(dst+"/"+name,data,0600); err!=nil { t.Fatal(err) }
    }
}
func TestYudiValidation(t *testing.T) {
    c:=incrementalSetup(t)
    c.SetIncrementalEnabled(true)
    if _,e:=c.PrepareBuildActions(nil);len(e)!=0 { t.Fatal(e) }
    if low,ok:=any(c).(releaseHashes);ok && low.ReleaseValidatedProviderHashes()!=0 { t.Fatal("incremental cache lost") }
    if e:=c.VerifyProvidersWereUnchanged();e!=nil { t.Fatal(e) }
    m:=c.moduleGroupFromName("MyBarModule",nil).modules.firstModule()
    for i,p:=range m.providers {
        if p!=nil {
            m.providerInitialValueHashes[i] ^= 1
            if e:=c.VerifyProvidersWereUnchanged(); len(e)!=1 || !strings.Contains(e[0].Error(),"modified after") { t.Fatalf("mismatch undetected: %v",e) }
            return
        }
    }
    t.Fatal("expected a provider")
}
GO
for stage in before after; do
    if [[ $stage == after ]]; then
        cp "$tmp/new/context.go" .
        cp "$tmp/new/bootstrap/command.go" bootstrap/
    fi
    mkdir "$tmp/$stage"
    YUDI_WRITER_TEST="../$stage" nice -n 17 "$go" test -p 1 -count=1 -v -run '^TestYudi' . ./bootstrap
done
diff -qr "$tmp/before" "$tmp/after"
(cd "$tmp/after" && sha256sum * && wc -c * | tail -1)
echo 'YUDI_FOX_BLUEPRINT_OUTPUT_MATCH'
