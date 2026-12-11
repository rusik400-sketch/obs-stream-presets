# Windows UI Automation. Only work inside a single new Firefox window with the exact editor URL.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$job = [Console]::In.ReadToEnd() | ConvertFrom-Json
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$ae = [System.Windows.Automation.AutomationElement]
$ts = [System.Windows.Automation.TreeScope]
$ct = [System.Windows.Automation.ControlType]
$firefox = Join-Path $env:ProgramFiles 'Mozilla Firefox\firefox.exe'

function Get-Controls($root, $type) {
    $filter = [System.Windows.Automation.PropertyCondition]::new($ae::ControlTypeProperty, $type)
    $root.FindAll($ts::Descendants, $filter)
}

function Get-Field($root, $id) {
    $filter = [System.Windows.Automation.PropertyCondition]::new($ae::AutomationIdProperty, $id)
    $root.FindFirst($ts::Descendants, $filter)
}

function Get-Value($item) {
    $item.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value
}

function Get-Button($root, $names) {
    $buttons = @(Get-Controls $root $ct::Button | Where-Object { $_.Current.Name -in $names })
    if ($buttons.Count -eq 1) { $buttons[0] }
}

function Wait-For($test, $message, $seconds = 10) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        $value = & $test
        if ($value) { return $value }
        Start-Sleep -Milliseconds 250
    } while ($timer.Elapsed.TotalSeconds -lt $seconds)
    throw $message
}

function Get-FirefoxWindows {
    $cond = [System.Windows.Automation.PropertyCondition]::new($ae::ClassNameProperty, 'MozillaWindowClass')
    $ae::RootElement.FindAll($ts::Children, $cond)
}

function Open-Editor {
    $before = @(Get-FirefoxWindows | ForEach-Object { $_.Current.NativeWindowHandle })
    Start-Process -FilePath $firefox -ArgumentList @('-new-window', $job.url) -WindowStyle Normal
    $script:window = Wait-For {
        $new = @(Get-FirefoxWindows | Where-Object { $_.Current.NativeWindowHandle -notin $before })
        if ($new.Count -eq 1) { $new[0] }
    } 'Не удалось определить новое окно Firefox.'
    $script:doc = Wait-For {
        $pages = @(Get-Controls $window $ct::Document | Where-Object { !$_.Current.IsOffscreen })
        if ($pages.Count -and (Get-Value $pages[0]) -ceq $job.url) { $pages[0] }
    } 'Проверь вход в Firefox и доступ к каналу. Затем повтори попытку.' 20
    Assert-Editor
}

function Assert-Editor {
    if ($doc.Current.IsOffscreen -or (Get-Value $doc) -cne $job.url -or
        @(Get-Controls $window $ct::TabItem).Count -ne 1) {
        throw 'Окно изменилось. Оставь редактор открытым в отдельном окне и повтори.'
    }
}

function Close-Editor($frame, $page) {
    try {
        if ((Get-Value $page) -ceq $job.url -and @(Get-Controls $frame $ct::TabItem).Count -eq 1) {
            $frame.GetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern).Close()
        }
    } catch { } # Twitch can close its popout on submit.
}

function Invoke-Control($item) {
    if (!$item) { throw 'Не удалось найти кнопку в редакторе.' }
    $item.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    Start-Sleep -Milliseconds 350
}

function Set-Field($item, $text) {
    $item.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern).ScrollIntoView()
    $item.SetFocus()
    $item.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).SetValue($text)
    Start-Sleep -Milliseconds 250
}

function Convert-GameName([string]$name) {
    # Ignore punctuation differences across stores, but retain numbers and sequel markers.
    ($name.Normalize().ToLowerInvariant() -replace '[\s,.:™®\x27\u2019\-–—]', '')
}

# Firefox's accessibility Invoke action blurs the Studio search before selecting.
# Send a click only to this window, after checking the exact UI element at its centre.
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public class PickerWindow {
 [StructLayout(LayoutKind.Sequential)] public struct Point {public int X,Y;}
 [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(Point pt);
 [DllImport("user32.dll")] public static extern bool ScreenToClient(IntPtr h,ref Point pt);
 [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h,uint flags);
 [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h,int msg,IntPtr wp, IntPtr lp);
 [DllImport("user32.dll")] public static extern bool SetProcessDPIAware();
}
'@
[void][PickerWindow]::SetProcessDPIAware()
function Invoke-StudioClick($item) {
 Assert-Editor
 $rect=$item.Current.BoundingRectangle
 $pt=[PickerWindow+Point]::new()
 $pt.X=[int]($rect.X+$rect.Width/2)
 $pt.Y=[int]($rect.Y+$rect.Height/2)
 $h=[PickerWindow]::WindowFromPoint($pt)
 if([PickerWindow]::GetAncestor($h,2).ToInt32() -ne $window.Current.NativeWindowHandle){throw 'Окно Firefox перекрыто. Оставь его на переднем плане.'}
 $hit=$ae::FromPoint([System.Windows.Point]::new($pt.X,$pt.Y))
 $walker=[System.Windows.Automation.TreeWalker]::RawViewWalker
 for($n=0;$n -lt 7 -and $hit -and !$hit.Equals($item);$n++){ $hit=$walker.GetParent($hit) }
 if(!$hit -or !$hit.Equals($item)){throw 'Подсказка сдвинулась. Повтори попытку.'}
 if(![PickerWindow]::ScreenToClient($h,[ref]$pt)){throw 'Не удалось проверить положение кнопки.'}
 $p=[IntPtr](($pt.Y -shl 16) -bor $pt.X)
 [void][PickerWindow]::PostMessage($h,512,[IntPtr]0,$p)
 [void][PickerWindow]::PostMessage($h,513,[IntPtr]1,$p)
 [void][PickerWindow]::PostMessage($h,514,[IntPtr]0,$p)
 Start-Sleep -Milliseconds 900
}

function Get-GameField {
    $section = Get-Field $doc 'category-container'
    if ($section) {
        $fields = @(Get-Controls $section $ct::Edit | Where-Object {
            $_.Current.Name -match '^(Название игры|Game title)(\s|$)'
        })
        if ($fields.Count -eq 1) { return $fields[0] }
    }
}

function Open-GameField {
    $more = Wait-For {
        if (Get-GameField) { return 'ready' }
        Get-Button $doc @('Показать дополнительные настройки', 'Развернуть', 'Show more', 'Show advanced settings')
    } 'Не найдены дополнительные настройки видео. Проверь вход в YouTube Studio.' 15
    if ($more -ne 'ready') { Invoke-Control $more }
    $field = Wait-For { Get-GameField } 'В YouTube Studio нет поля игры. Проверь категорию «Игры» и канал.'
    Start-Sleep -Milliseconds 600
    return $field
}

function Set-YouTubeGame($field) {
    $initial = Get-Value $field
    if ((Convert-GameName $initial) -eq $wanted) { return $false }
    Set-Field $field $job.game
    $options = @(Wait-For {
        Get-Controls $doc $ct::ListItem | Where-Object { $_.Current.AutomationId -match '^text-item-[1-9]\d*$' }
    } 'YouTube не предложил игру. Уточни название для поиска.')
    $choices = @($options | Where-Object {
        $label = $_.Current.Name.Trim()
        (Convert-GameName $label) -eq $wanted -or
            (Convert-GameName ($label -replace '\s+(19|20)\d{2}$','')) -eq $wanted
    })
    if ($choices.Count -ne 1) { throw 'Нет единственного точного совпадения. Выбери игру в Studio вручную.' }
    $choice = $choices[0]
    $label = $choice.Current.Name.Trim()
    if ($choice.Current.IsOffscreen) {
        $choice.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern).ScrollIntoView()
        Start-Sleep -Milliseconds 300
    }
    Invoke-StudioClick $choice
    $selected = Get-Value $field
    if (!$selected -or ($label -ine $selected -and ($label -replace '\s+(19|20)\d{2}$','') -ine $selected) -or
        @(Get-Controls $doc $ct::ListItem | Where-Object { $_.Current.AutomationId -match '^text-item-' -and !$_.Current.IsOffscreen }).Count) {
        throw 'Studio не подтвердила выбор игры. Проверь подсказку вручную.'
    }
    $script:wanted = Convert-GameName $selected
    return $true
}

function Test-Radio($button) {
    $button.GetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected
}

function Set-AudienceOption($pattern, $checkOnly) {
    $buttons = @(Get-Controls $doc $ct::RadioButton | Where-Object { $_.Current.Name -match $pattern })
    if ($buttons.Count -ne 1) { throw 'Проверь настройки аудитории в YouTube Studio.' }
    $option = $buttons[0]
    if (Test-Radio $option) { return $false }
    if ($checkOnly) { throw 'YouTube не подтвердил ограничения 18+. Проверь аудиторию в Studio.' }
    $option.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern).ScrollIntoView()
    Start-Sleep -Milliseconds 400
    Invoke-StudioClick $option
    if (!(Test-Radio $option)) { throw 'Не удалось выбрать ограничение аудитории YouTube.' }
    return $true
}

function Set-Audience($checkOnly) {
    if (!$job.content) { return $false }
    [void](Wait-For { Get-Controls $doc $ct::RadioButton } 'Нет настроек аудитории YouTube.')
    $kids = Set-AudienceOption '^(Нет, это видео не для детей|No, it.s not made for kids)' $checkOnly
    $adults = '^(Видео только для тех, кому есть 18|Yes, restrict my video to viewers over 18)'
    if (!(Get-Controls $doc $ct::RadioButton | Where-Object { $_.Current.Name -match $adults })) {
        Invoke-Control (Get-Button $doc @('Возрастные ограничения','Age restriction','Age restriction (advanced)'))
    }
    $age = Set-AudienceOption $adults $checkOnly
    return ($kids -or $age)
}

function Set-YouTubeInfo {
    $field = Open-GameField
    $initial = Get-Value $field
    $ageChanged = Set-Audience $false
    $gameChanged = Set-YouTubeGame $field
    if (!$ageChanged -and !$gameChanged) { return $false }
    [void](Set-Audience $true)
    if ($job.preview) {
        Invoke-StudioClick (Get-Button $doc @('Отменить изменения','Undo changes'))
        if ((Get-Value $field) -cne $initial) { throw 'Проверь отмену локального выбора.' }
    } else {
        Invoke-StudioClick (Get-Button $doc @('Сохранить','Save'))
    }
    return $true
}

$labelNames = @{
    ProfanityVulgarity = '^(Значительное употребление ненормативной лексики|Significant Profanity)'
    ViolentGraphic = '^(Насилие и натуралистичное изображение насилия|Violent and Graphic)'
    SexualThemes = '^(Сексуализированные темы|Sexual Themes)$'
    DrugsIntoxication = '^(Наркотики, опьянение|Drugs, Intoxication)'
    Gambling = '^(Азартные игры|Gambling)$'
    DebatedSocialIssuesAndPolitics = '^(Политика и острые социальные вопросы|Politics and Sensitive Social Issues|Debated Social Issues and Politics)$'
}

function Test-Toggle($item) {
    $state = $item.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState
    if ($state -eq 'Indeterminate') { throw 'Не удалось определить состояние отметки.' }
    return $state -eq 'On'
}

function Set-TwitchLabels($checkOnly) {
    if (!$job.content) { return }
    $button = Get-Button $doc @('Выберите метки','Select Labels','Select labels')
    if (!$button) { throw 'Не найдена классификация контента Twitch.' }
    $menu = $button.GetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern)
    $menu.Expand()
    Start-Sleep -Milliseconds 400
    foreach ($entry in $job.content.PSObject.Properties) {
        $pattern = $labelNames[$entry.Name]
        if (!$pattern) { throw 'Неизвестная метка Twitch.' }
        $items = @(Get-Controls $doc $ct::CheckBox | Where-Object { $_.Current.Name -match $pattern })
        if ($items.Count -ne 1) { throw 'Не найдена нужная метка Twitch. Проверь классификацию в редакторе.' }
        $box = $items[0]
        if ((Test-Toggle $box) -eq $entry.Value) { continue }
        if ($checkOnly -or !$box.Current.IsEnabled) { throw ('Проверь метку Twitch «' + $box.Current.Name + '».') }
        $box.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
        Start-Sleep -Milliseconds 350
        if ((Test-Toggle $box) -ne $entry.Value) { throw ('Не изменилась метка Twitch «' + $box.Current.Name + '».') }
    }
    # Twitch replaces the menu trigger with a modal in Firefox.
    $close = Get-Button $doc @('Закрыть диалоговое окно','Close dialog','Close modal')
    if ($close) { Invoke-Control $close }
    else { $menu.Collapse() }
    [void](Wait-For { Get-Button $doc @('Готово','Done') } 'Закрой меню меток Twitch и повтори.')
}

function Get-KickSwitch {
    # Never use the dashboard's one-click action. Edit the modal form for the signed-in channel.
    [void](Wait-For {
        Get-Controls $doc $ct::Button | Where-Object {
            $_.Current.AutomationId -like 'radix-*' -and $_.Current.Name -ieq $job.channel
        }
    } 'В Firefox не подтверждён канал Kick. Проверь аккаунт.')
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $edit = Wait-For {
        $available = @(Get-Controls $doc $ct::Button | Where-Object {
            $_.Current.Name -in @('Редактировать','Edit','Edit Stream Info') -and
            ($walker.GetParent($_).FindAll($ts::Children,[System.Windows.Automation.Condition]::TrueCondition) |
                Where-Object { $_.Current.Name -match 'Информация о трансляции во всплывающем окне|Pop.?out Stream Info|Stream Info Pop.?out' })
        })
        if ($available.Count -eq 1) { $available[0] }
    } 'Не найден редактор информации о стриме Kick.'
    # The dashboard can replace the edit button while hydrating its layout.
    # Expand() sometimes returns without opening the modal in Firefox.
    Start-Sleep -Seconds 3
    $edit.GetCurrentPattern([System.Windows.Automation.ScrollItemPattern]::Pattern).ScrollIntoView()
    Start-Sleep -Milliseconds 300
    Invoke-StudioClick $edit
    Start-Sleep -Milliseconds 900
    $script:doc = Get-Controls $window $ct::Document | Where-Object {
        !$_.Current.IsOffscreen -and (Get-Value $_) -ceq $job.url
    } | Select-Object -First 1
    Assert-Editor
    return Wait-For {
        if (!(Get-Button $doc @('Сохранить','Save'))) { return }
        $label = Get-Controls $doc $ct::Group | Where-Object { $_.Current.Name -match 'Только для взрослых от 18 лет|18\+|18 years|Mature' }
        if (!$label) { return }
        $switches = @(Get-Controls $doc $ct::Button | Where-Object {
            !$_.Current.Name -and $_.GetSupportedPatterns() -contains [System.Windows.Automation.TogglePattern]::Pattern
        })
        if ($switches.Count -eq 1) { $switches[0] }
    } 'В форме Kick не найден переключатель 18+.'
}

function Set-KickAudience {
    $switch = Get-KickSwitch
    if (Test-Toggle $switch) { return $false }
    Assert-Editor
    $switch.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
    Start-Sleep -Milliseconds 450
    if (!(Test-Toggle $switch)) { throw 'Kick не подтвердил выбор 18+.' }
    if ($job.preview) { Invoke-Control (Get-Button $doc @('Отмена','Cancel')) }
    else { Invoke-StudioClick (Get-Button $doc @('Сохранить','Save')) }
    return $true
}

function Test-Category {
    if (Get-Field $doc 'Category-Selector') { return $false }
    $images = @(Get-Controls $doc $ct::Image | Where-Object { (Convert-GameName $_.Current.Name) -eq $wanted })
    return $images.Count -eq 1
}

function Set-TwitchCategory {
    if (Test-Category) { return }
    if (!(Get-Field $doc 'Category-Selector')) {
        Invoke-Control (Get-Button $doc @('Cancel', 'Удалить категорию', 'Clear category'))
    }
    $query = Wait-For { Get-Field $doc 'Category-Selector' } 'Не найден поиск категорий Twitch.'
    Set-Field $query $job.game
    $rows = @(Wait-For {
        Get-Controls $doc $ct::ListItem | Where-Object { @(Get-Controls $_ $ct::Image).Count }
    } 'Twitch не предложил категории. Уточни название игры.')
    $choices = @($rows | Where-Object {
        $images = @(Get-Controls $_ $ct::Image)
        $images.Count -eq 1 -and (Convert-GameName $images[0].Current.Name) -eq $wanted
    })
    if ($choices.Count -ne 1) { throw 'Нет единственной точной категории Twitch. Уточни название игры.' }
    Invoke-Control $choices[0]
    [void](Wait-For { Test-Category } 'Twitch не подтвердил игровую категорию.')
}

function Test-Tag($name) {
    $found = @(Get-Controls $doc $ct::List | ForEach-Object { Get-Controls $_ $ct::Button } |
        Where-Object { $_.Current.Name -ieq $name })
    return $found.Count -gt 0
}

function Get-TwitchTitle {
    Wait-For { Get-Field $doc 'edit-broadcast-title-formgroup' } 'Проверь вход в Twitch и доступ к каналу.' 15
}

function Set-TwitchInfo {
    $title = Get-TwitchTitle
    [void](Wait-For { Get-Field $doc 'Tags-Selector' } 'Не найден редактор тегов Twitch.')
    Set-TwitchCategory
    Set-Field $title $job.title
    foreach ($tag in $job.tags) {
        if (Test-Tag $tag) { continue }
        Set-Field (Get-Field $doc 'Tags-Selector') $tag
        Invoke-Control (Get-Button $doc @('Добавить тег','Add tag'))
        if (!(Test-Tag $tag)) { throw 'Проверь теги Twitch. Возможно, уже добавлено 10 тегов.' }
    }
    if ((Get-Value $title) -cne $job.title -or !(Test-Category)) {
        throw 'Twitch не подтвердил поля. Проверь редактор.'
    }
    Set-TwitchLabels $false
    Assert-Editor
    $submit = Get-Button $doc @('Готово','Done')
    if (!$submit) { throw 'Не найдена кнопка «Готово» в Twitch.' }
    if (!$job.preview) { Invoke-Control $submit }
    return $true
}

function Test-Saved {
    if ($job.platform -eq 'kick') { return Test-Toggle (Get-KickSwitch) }
    if ($job.platform -eq 'youtube') {
        $field = Open-GameField
        [void](Set-Audience $true)
        return Wait-For { (Convert-GameName (Get-Value $field)) -eq $wanted } 'Проверь сохранение игры в YouTube Studio.'
    }
    [void](Get-TwitchTitle)
    [void](Wait-For {
        $title = Get-Field $doc 'edit-broadcast-title-formgroup'
        if (!$title -or (Get-Value $title) -cne $job.title -or !(Test-Category)) { return $false }
        foreach ($tag in $job.tags) { if (!(Test-Tag $tag)) { return $false } }
        return $true
    } 'Проверь заголовок, категорию и теги в Twitch. Не удалось подтвердить сохранение.')
    Set-TwitchLabels $true
    return $true
}

try {
    $wanted = Convert-GameName $job.game
    if (!$wanted) { throw 'Введите название игры.' }
    if (!(Test-Path -LiteralPath $firefox)) { throw 'Для автозаполнения нужен Firefox.' }
    Open-Editor
    if ($job.verify_only) {
        if (!(Test-Saved)) { throw 'Ограничение не подтверждено.' }
        $changed = $false
    }
    elseif ($job.platform -eq 'youtube') { $changed = Set-YouTubeInfo }
    elseif ($job.platform -eq 'kick') { $changed = Set-KickAudience }
    else { $changed = Set-TwitchInfo }
    if ($changed -and !$job.preview) {
        $original = $window
        $oldPage = $doc
        Start-Sleep -Seconds 2
        Open-Editor
        if (!(Test-Saved)) { throw 'Не удалось подтвердить сохранение. Проверь результат в Firefox.' }
        Close-Editor $original $oldPage
    }
    Close-Editor $window $doc
    [Console]::WriteLine('OK')
} catch {
    $message = 'Редактор Firefox недоступен. Проверь вход и результат в браузере.'
    if ($_.Exception.Message -match '^[А-ЯЁ]') { $message = $_.Exception.Message }
    if ($job.preview) { $message = 'Line ' + $_.InvocationInfo.ScriptLineNumber + ': ' + $_.Exception.Message }
    [Console]::WriteLine('ERROR:' + $message)
    exit 1
}
