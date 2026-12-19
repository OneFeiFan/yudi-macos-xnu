function val(word) { sub(/^[^=]*=/,"",word); return word }
/^m2v_map / {
 print
 c=val($2); t="t" val($3); b=val($4); h=val($5); r=0+val($6); a=val($7); role=val($8)
 if (!c || r<1 || r>b/4096 || (a!="0" && a!="1") || seen[t]++ || h!="system") bad=1
 if (role=="control" && b==540672) {
   if (ctl[c]++) bad=1
   rings[t]=c; nc++; control_aliases+=a
 } else if (role=="data" && (b==16384 || b==32768)) {
   if (b==16384) { if (small[c]++) bad=1; lens[t]=13120 }
   else { large++; lens[t]=20992 }
   by[t]=c; data[c]++; n++; aliases+=a
 } else bad=1
}
/^shared map token=/ { t="t" val($3); if (t in shared) bad=1; shared[t]=val($4) }
/^backing token=/ { t="t" val($2); backed[t]++; if ($3=="kind=Some(ImportedAsDmaBuf)") imported[t]++ }
/^hostcall seq=/ {
 if ($7!="status=0") bad=1
 if ($4=="op=5") { t="t" val($5); if (t in released) bad=1; released[t]=val($3) }
 if ($4=="op=2") closed[val($3)]++
}
/^ring session bindings=/ { id=val($5); if ($4!="renderer_error=0" || id in settled) bad=1; settled[id]=val($3) }
END {
 for(i in ctl) if (small[i]!=1 || closed[i]!=1 || !(i in settled) || settled[i]!=data[i]) bad=1
 # A ring may close implicitly at task exit. A successful explicit UNMAP must belong to that session.
 for(t in rings) if((t in shared)||(t in backed)||((t in released)&&released[t]!=rings[t])) bad=1
 for(t in lens) if(!(by[t] in ctl)||shared[t]!=lens[t]||imported[t]!=1||released[t]!=by[t]) bad=1
 if(bad||nc!=2||n!=3||large!=1) exit 1
 printf "SCATTER_MAP_PASS controls=%d system=%d aliases=%d control_aliases=%d\n",nc,n,aliases,control_aliases
}
