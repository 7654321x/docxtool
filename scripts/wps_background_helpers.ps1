# Classify only signed, nonediting helpers. Never read titles, document paths or COM.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class WpsHelperInventory {
  delegate bool Visit(IntPtr hwnd, IntPtr data);
  [DllImport("user32.dll")] static extern bool EnumWindows(Visit f, IntPtr d);
  [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr h, Visit f, IntPtr d);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h,StringBuilder name,int size);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("shell32.dll",CharSet=CharSet.Unicode)] static extern IntPtr CommandLineToArgvW(string cmd, out int count);
  [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr h);
  public static string[] Args(string cmd) {
    int n; var mem=CommandLineToArgvW(cmd,out n); if(mem==IntPtr.Zero) return new string[0];
    try {var a=new string[n]; for(int i=0;i<n;i++)a[i]=Marshal.PtrToStringUni(Marshal.ReadIntPtr(mem,i*IntPtr.Size));return a;}
    finally {LocalFree(mem);}
  }
  public static bool NoEditorWindows(uint target) {
    bool ok=true;
    Visit check=(h,d)=>{uint pid; GetWindowThreadProcessId(h,out pid); if(pid==target){
      var cls=new StringBuilder(257);
      if(GetClassName(h,cls,cls.Capacity)==0 || IsWindowVisible(h) ||
        !System.Text.RegularExpressions.Regex.IsMatch(cls.ToString(),
        @"^(?:QEventDispatcherWin32_Internal_Widget[0-9]*|Chrome_SystemMessageWindow|Chrome_WidgetWin_0|Base_PowerMessageWindow|__#_ACCOUNTSDK.*|KAccountWnd_Kso_classname_qingSdk|MSCTFIME UI|IME)$")) ok=false;
    }return true;};
    return EnumWindows((h,d)=>{check(h,d);EnumChildWindows(h,check,d);return true;},IntPtr.Zero) && ok;
  }
}
"@
$view=[Microsoft.Win32.RegistryKey]::OpenBaseKey('ClassesRoot','Registry32')
$cls=$view.OpenSubKey('Kwps.Application\CLSID').GetValue('')
$launch=$view.OpenSubKey("CLSID\$cls\LocalServer32").GetValue('')
$expected=[IO.Path]::GetFullPath(([WpsHelperInventory]::Args($launch))[0])
$session=(Get-Process -Id $PID).SessionId
$helpers=@(foreach($rec in @(Get-CimInstance Win32_Process -Filter "Name='wps.exe' AND SessionId=$session")) {
  try {
    if(!$rec.CommandLine -or !$rec.ExecutablePath -or [IO.Path]::GetFullPath($rec.ExecutablePath) -ne $expected) {continue}
    $argv=@([WpsHelperInventory]::Args($rec.CommandLine))
    $offset=[array]::IndexOf([string[]]@($argv|ForEach-Object {$_.ToLowerInvariant()}), '-entry=entrypoint')
    if($offset -lt 1 -or $offset+1 -ge $argv.Count) {continue}
    $entry=[IO.Path]::GetFullPath($argv[$offset+1])
    $name=[IO.Path]::GetFileName($entry)
    if (!(($name -eq 'aspcenter.dll' -and $argv -contains '--host') -or
          ($name -eq 'jsapibrowser.dll' -and @($argv -match '^--server(?:=|$)').Count -gt 0))) {continue}
    $proc=Get-Process -Id $rec.ProcessId
    $modules=@($proc.Modules)
    if (!$modules.Count -or !@($modules | Where-Object {[IO.Path]::GetFullPath($_.FileName) -eq $entry}).Count -or
        @($modules | Where-Object {$_.ModuleName -match 'writer|wpscore|kwps|wpsoffice'}).Count) {continue}
    $s1=Get-AuthenticodeSignature -LiteralPath $expected
    $s2=Get-AuthenticodeSignature -LiteralPath $entry
    if ($s1.Status -ne 'Valid' -or $s2.Status -ne 'Valid' -or
        $s1.SignerCertificate.Thumbprint -ne $s2.SignerCertificate.Thumbprint) {continue}
    if ([WpsHelperInventory]::NoEditorWindows($rec.ProcessId) -and !$proc.HasExited) {[int]$rec.ProcessId}
  } catch { continue } # A failed helper proof remains a possible Writer.
})
@{helpers=$helpers} | ConvertTo-Json -Compress
