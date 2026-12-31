-- SPDX-License-Identifier: GPL-2.0-or-later
on run argv
 set op to item 1 of argv
 set base to item 2 of argv
 set marker to "&run=" & (last word of base)
 set page to "http://127.0.0.1:18937/stress.html?seconds="
 set suffix to "&load=150&seed=20261202&beacon=/metrics" & marker
 tell application "Safari"
  if op is "browser" or op is "windows" then
   activate
   if op is "browser" then
    make new document with properties {URL:page & "240" & suffix}
    set bounds of front window to {30, 40, 760, 720}
   else
    make new document with properties {URL:"http://127.0.0.1:18937/health?" & marker}
    set bounds of front window to {800, 480, 1260, 760}
   end if
   return "YUDI_WINDOW_NEW action=" & op & " id=" & id of front window
  end if
  -- Closing a window renumbers the ones behind it. Start at the back.
  repeat with wi from (count of windows) to 1 by -1
   set win to window wi
   set addr to URL of current tab of win
   if (addr starts with "http://127.0.0.1:18937/") and (addr contains marker) then
    if op is "close" then
     if (count of tabs of win) is 1 then close win
    else if addr starts with page then
     set wid to id of win
     if op is "enlarge" then set bounds of win to {5, 30, 1275, 737}
     if op is "resize" then set bounds of win to {30, 40, 720, 710}
     if op is "minimize" then set miniaturized of win to true
     if op is "restore" then set miniaturized of win to false
     if op is "browser-post" then set URL of current tab of win to page & "90" & suffix
     if op is not "minimize" then
      set index of win to 1
      activate
     end if
     set b to bounds of window id wid
     return "YUDI_WINDOW action=" & op & " id=" & wid & " mini=" & (miniaturized of window id wid) & " bounds=" & (item 1 of b) & "," & (item 2 of b) & "," & (item 3 of b) & "," & (item 4 of b)
    end if
   end if
  end repeat
 end tell
 if op is not "close" then error "Target Safari window unavailable"
end run
