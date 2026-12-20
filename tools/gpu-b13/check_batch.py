#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile the patched Rust recording loop against a command sink, no GPU needed."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

KEY = "crates/metal2vulkan-runtime/src/render.rs"
HERE = Path(__file__).resolve().parent


def check(root):
    code = (root / KEY).read_bytes()
    assert sha256(code).hexdigest() == json.loads((HERE / "overlay.json").read_text())[KEY][1]
    text = code.decode()
    loop = text[text.index("            let ext = self.extended.as_ref().filter(|_| strides);"):
                text.index("            if let Some(index) = self.index.filter(|index| bound.index_buffer(index))")]
    routes = text[text.index("            let matches = |r: &Routed|"):
                  text.index("            yudi_batch(0, u64::from(hit), 0, 0);")]
    source = r"""
use std::cell::RefCell;
type V = (u32, u64, u64, u64);
thread_local!{ static LOG: RefCell<Vec<V>> = RefCell::new(vec![]); }
struct Bound([Option<V>; 16]);
impl Bound {
    fn vertex_buffer(&mut self, i:u32, b:u64, o:u64, s:Option<u64>) -> bool {
        let v = (i,b,o,s.unwrap_or_default());
        self.0[i as usize].replace(v) != Some(v)
    }
}
struct Ext { bind_vertex_buffers2: unsafe fn((),u32,u32,*const u64,*const u64,*const u64,*const u64) }
unsafe fn emit(_:(),i:u32,n:u32,b:*const u64,o:*const u64,size:*const u64,s:*const u64) {
    assert!(size.is_null() && (1..=4).contains(&n));
    for j in 0..n as usize {
        LOG.with(|l| l.borrow_mut().push((i+j as u32,*b.add(j),*o.add(j),*s.add(j))));
    }
}
struct Device;
impl Device {
    unsafe fn cmd_bind_vertex_buffers(&self, cb:(),i:u32,b:&[u64],o:&[u64]){
        assert_eq!(b.len(),o.len());
        emit(cb,i,b.len() as u32,b.as_ptr(),o.as_ptr(),std::ptr::null(),[0;4].as_ptr());
    }
}
fn yudi_batch(_:u64,_:u64,_:u64,_:u64){}
struct Draw { vertex_buffers: Vec<V>, extended: Option<Ext> }
impl Draw {
    unsafe fn record(&self, bound:&mut Bound, strides:bool)->usize {
        let (raw,cb,mut recorded)=(Device,(),0);
        // RECORD
        recorded
    }
}
use std::sync::Arc;
#[derive(Clone)] struct State(u32);
impl State {
    fn same(&self,other:&Self)->bool {self.0==other.0}
    fn routed(&self,_:&u32,route:impl FnOnce()->Result<u32,()>)->Result<u32,()> {route()}
}
struct ShapeInputs;
impl ShapeInputs {
    fn route(s:&State,pass:&u32)->Result<u32,()> {if s.0==0 {Err(())} else {Ok(s.0*100+pass)}}
    fn colors_by(&self,_:&State,r:&u32)->u32 {*r}
}
struct Routed { routing:Result<u32,()>, colors:Option<Arc<u32>>, state:State, pass:u32 }
struct Pass { routed:Option<Routed>, recent_routes:Vec<Routed> }
impl Pass {
    fn shape_inputs(&self)->ShapeInputs {ShapeInputs}
    fn set(&mut self, graphics:&State, pass:u32)->bool {
        // ROUTE
        hit
    }
}
fn main(){
    let mut p = Pass{routed:None,recent_routes:vec![]};
    for (s,fmt,hit) in [(1,1,false),(2,1,false),(1,1,true),(1,2,false),(1,1,true),
                        (0,1,false),(2,1,true),(0,1,false)] {
        assert_eq!(p.set(&State(s),fmt),hit);
        assert_eq!(p.routed.as_ref().unwrap().colors.as_deref().copied(),ShapeInputs::route(&State(s),&fmt).ok());
    }
    for i in 1..200 { p.set(&State(i),0);assert!(p.recent_routes.len()<=4); }
    let mut cases=0;
    for dynamic in [false,true] {
        for extended in [false,true] {
            let mut refstate=Bound([None;16]);
            let mut state=Bound([None;16]);
            for mask in 0..256 {
                for order in [vec![0,1,2,3,4,5,6,7],vec![7,1,2,0,1,5,6,6,3],vec![]] {
                    let mut rows=vec![];
                    let mut want=vec![];
                    for (j,&i) in order.iter().enumerate() {
                        let base=if mask & (1<<i) != 0 {256} else {0};
                        let (b,o,s)=(j as u64+100,base+16*i as u64,base+8);
                        rows.push((i,b,o,s));
                        let step=(dynamic && extended).then_some(s);
                        if refstate.vertex_buffer(i,b,o,step) {want.push((i,b,o,step.unwrap_or(0)));}
                    }
                    let d=Draw{vertex_buffers:rows,extended:extended.then_some(Ext{bind_vertex_buffers2:emit})};
                    let n=unsafe{d.record(&mut state,dynamic)};
                    if mask==0 && order.len()==8 {assert_eq!(n,2);}
                    assert!(n<=want.len());
                    assert_eq!(LOG.with(|l| l.take()),want);
                    assert_eq!(state.0,refstate.0);
                    cases+=1;
                }
            }
        }
    }
    println!("routes=ok bounded=4 vertex_cases={cases} order/offset/stride=ok consecutive=8->2");
}
""".replace("// RECORD", loop).replace("// ROUTE", routes)
    with tempfile.TemporaryDirectory() as t:
        path = Path(t)
        (path / "batch.rs").write_text(source)
        subprocess.run(["rustc", "--edition=2021", "batch.rs", "-o", "batch"], cwd=t, check=True)
        subprocess.run([str(path / "batch")], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("patched_vendor", type=Path)
    check(parser.parse_args().patched_vendor)
