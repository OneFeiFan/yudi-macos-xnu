-- SPDX-License-Identifier: GPL-3.0-or-later
-- Standard Additions only. No authentication, automatic login or network calls.
on run argv
    set phase to item 1 of argv
    set heading to "yudi · 开始使用"
    if phase is "start" or phase is "backed" then
        set localClock to do shell script "/bin/date '+%Y-%m-%d  %H:%M  %z'"
        set utcClock to do shell script "/bin/date -u '+%Y-%m-%d  %H:%M'"
        set noteText to "本机  " & localClock & return & "UTC   " & utcClock & return & return & "如果时间不对，请在“通用 → 日期与时间”中核对。添加拼音请前往“键盘 → 文本输入”。"
        if phase is "backed" then
            set optionName to "还原语言"
            set confirmText to "要恢复此账号之前的语言顺序吗？如果之后又改过语言，将保留你的改动。"
        else
            set optionName to "设为简体中文"
            set confirmText to "将简体中文排在当前账号的语言列表首位，保留原有语言和地区。可再次打开本工具还原。"
        end if
        try
            set picked to button returned of (display dialog noteText with title heading buttons {"关闭", "系统设置", optionName} default button 1 cancel button 1)
            if picked is "系统设置" then return "settings"
            if picked is not optionName then return "cancel"
            set approved to button returned of (display dialog confirmText with title heading buttons {"取消", optionName} default button 1 cancel button 1)
            if approved is not optionName then return "cancel"
            if phase is "backed" then return "restore"
            return "prefer-hans"
        on error number -128
            return "cancel"
        end try
    else if phase is "saved" then
        set noteText to "已核对语言顺序。请保存工作后自行重新登录。输入法和登录窗口设置保持原样。"
    else if phase is "unchanged" then
        set noteText to "简体中文已排在第一位，无需更改。"
    else if phase is "changed" then
        set noteText to "语言或备份状态已经改变。本次未写入，请重新打开工具。"
    else
        set noteText to "无法确认语言设置。请检查当前账号，在“系统设置 → 通用 → 语言与地区”核对语言顺序。请保留已有备份。"
    end if
    display dialog noteText with title heading buttons {"好"} default button 1
    return "done"
end run
