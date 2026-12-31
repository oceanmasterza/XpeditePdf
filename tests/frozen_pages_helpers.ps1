# Shared by generated Pages workflows after frozen_edit_helpers.ps1 verifies the Editor.
function Invoke-SuiteMenu([string]$Name, [string]$Button='Pages') {
    # App activation can dismiss a popup asynchronously. Retry opening only
    # if the exact popup disappeared before sending any activation key.
    for ($attempt=1;$attempt -le 4;$attempt++) {
        Start-Sleep -Milliseconds 400
        Invoke-SuiteButton $Button
        $control = Wait-SuiteElement $Name
        if ($target.HasExited -or $control.Current.ProcessId -ne $TestProcessId) { throw "Lost Editor" }
        $rect = $control.Current.BoundingRectangle
        $x=[int]($rect.Left+$rect.Width/2)
        $y=[int]($rect.Top+$rect.Height/2)
        $popup=[ManagementDialog]::Popup($TestProcessId,$x,$y)
        try {
            # The number of options grows with the application. Allow one
            # traversal from any starting row and entry into the menu.
            $menu = [System.Windows.Automation.AutomationElement]::FromHandle($popup)
            $menuType = [System.Windows.Automation.PropertyCondition]::new(
                [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
                [System.Windows.Automation.ControlType]::MenuItem)
            $rows = $menu.FindAll($descendants, $menuType).Count
            if ($rows -lt 1 -or $menu.Current.ProcessId -ne $TestProcessId) {
                throw "Cannot identify the owned $Button menu"
            }
            for ($i=0;$i -le $rows -and -not $control.Current.HasKeyboardFocus;$i++) {
                if (-not [ManagementDialog]::MenuKey($popup,$TestProcessId,38)) {
                    throw "Popup closed during navigation"
                }
                Start-Sleep -Milliseconds 90
            }
            if (-not $control.Current.HasKeyboardFocus -or $control.Current.Name -ne $Name -or
                $target.HasExited -or $control.Current.ProcessId -ne $TestProcessId) {
                throw "Cannot confirm menu focus on $Name"
            }
        } catch {
            if ($target.HasExited -or [ManagementDialog]::OpenPopup($popup,$TestProcessId)) { throw }
            Write-Output "Popup dismissed before activation on attempt $attempt"
            continue
        }
        if (-not [ManagementDialog]::MenuKey($popup,$TestProcessId,13)) {
            Write-Output "Popup dismissed before Enter on attempt $attempt"
            continue
        }
        Write-Output "Invoked $Name with verified keyboard focus after $i steps in $rows rows"
        return
    }
    throw "Menu lost focus before activating $Name"
}

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class ManagementDialog {
    [StructLayout(LayoutKind.Sequential)] struct Point { public int x,y; }
    [DllImport("user32")] static extern IntPtr WindowFromPoint(Point pt);
    [DllImport("user32")] static extern bool ScreenToClient(IntPtr h, ref Point pt);
    public static IntPtr Popup(int pid, int x, int y) {
        Point pt=new Point{x=x,y=y};
        IntPtr h=WindowFromPoint(pt);
        int p; GetWindowThreadProcessId(h,out p);
        if(p!=pid || !IsWindowVisible(h) || !ScreenToClient(h,ref pt))
            throw new Exception("Menu not visible in the test Editor");
        var name=new StringBuilder(200);
        GetClassName(h,name,name.Capacity);
        Console.WriteLine("Test menu "+name+" at "+pt.x+","+pt.y);
        if (!name.ToString().StartsWith("Qt") || !name.ToString().Contains("Popup") ||
            !IsWindowEnabled(h)) throw new Exception("Missing menu");
        return h;
    }
    [DllImport("user32")] static extern uint MapVirtualKey(uint code,uint mode);
    public static bool OpenPopup(IntPtr h,int pid) {
        int p; GetWindowThreadProcessId(h,out p);
        return p==pid && IsWindowVisible(h);
    }
    // Send only client messages to the verified hidden test dialog.
    public static void VectorDrag(IntPtr h,int pid,int x,int y,int endX,int endY) {
        if(String.IsNullOrEmpty(Environment.GetEnvironmentVariable("ASTRA_CHECK_DESKTOP")))
            throw new Exception("Private desktop required");
        for(int n=0;n<30 && OpenPopup(h,pid) && !IsWindowEnabled(h);n++)
            System.Threading.Thread.Sleep(100);
        uint[] sequence={0x200,0x201,0x200,0x202};
        for(int i=0;i<sequence.Length;i++){
            Point pt=new Point{x=i<2?x:endX,y=i<2?y:endY};
            if(!OpenPopup(h,pid)) throw new Exception("Unowned dialog");
            Console.WriteLine("Step "+i+" title "+Read(h)+" hwnd "+h+" enabled "+IsWindowEnabled(h)+" at "+pt.x+","+pt.y+" hit "+WindowFromPoint(pt));
            if(!IsWindowEnabled(h) || Read(h)!="Edit vector path" ||
               WindowFromPoint(pt)!=h || !ScreenToClient(h,ref pt) ||
               pt.x<0 || pt.y<0 || pt.x>32767 || pt.y>32767 ||
               !PostMessage(h,sequence[i],(IntPtr)(i==1 || i==2 ? 1 : 0),(IntPtr)(pt.x | pt.y<<16)))
                throw new Exception("Lost verified vector dialog");
            System.Threading.Thread.Sleep(140);
        }
    }
    public static bool MenuKey(IntPtr h,int pid,uint key) {
        int p; GetWindowThreadProcessId(h,out p);
        int scan = (int)(MapVirtualKey(key,0)<<16) | 1;
        if(key==38) scan |= 1<<24;
        if(p!=pid || !IsWindowVisible(h)) return false;
        if(!IsWindowEnabled(h) || !PostMessage(h,256,(IntPtr)key,(IntPtr)scan))
            throw new Exception("Cannot post menu key down "+key);
        // Enter can destroy the popup before key up. Never retry a posted
        // activation. The caller must verify the resulting dialog separately.
        if(OpenPopup(h,pid) && !PostMessage(h,257,(IntPtr)key,(IntPtr)(scan|unchecked((int)0xc0000000)))
            && OpenPopup(h,pid)) throw new Exception("Cannot post menu key up "+key);
        return true;
    }
    delegate bool Visit(IntPtr hwnd, IntPtr value);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr parent, Visit visit, IntPtr value);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out int proc);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder name, int length);
    [DllImport("user32")] static extern int GetDlgCtrlID(IntPtr hwnd);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr hwnd);
    [DllImport("user32")] static extern IntPtr GetWindow(IntPtr hwnd, uint command);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr hwnd,uint msg,IntPtr w,StringBuilder b);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr hwnd,uint msg,IntPtr w,IntPtr l);
    static string Read(IntPtr h) {
        StringBuilder b=new StringBuilder(4096);
        SendMessage(h,13,(IntPtr)b.Capacity,b);
        return b.ToString();
    }
    static bool Owned(IntPtr h,int pid,string cls) {
        int p; GetWindowThreadProcessId(h,out p);
        var b=new StringBuilder(100);
        GetClassName(h,b,b.Capacity);
        return p==pid && IsWindowVisible(h) && b.ToString()==cls;
    }

    [DllImport("user32")] static extern bool EnumWindows(Visit fn,IntPtr param);
    public static bool CloseClean(int pid, string title) {
        // Process.MainWindowHandle can briefly identify the dismissed message
        // box instead of the document. Close only the exact, enabled owner.
        IntPtr owner=IntPtr.Zero;
        int count=0;
        EnumWindows(delegate(IntPtr h, IntPtr arg) {
            int p; GetWindowThreadProcessId(h,out p);
            if (p==pid && IsWindowVisible(h) && IsWindowEnabled(h) &&
                GetWindow(h,4)==IntPtr.Zero && Read(h)==title) {
                owner=h; count++;
            }
            return true;
        },IntPtr.Zero);
        if(count!=1) return false;
        int current; GetWindowThreadProcessId(owner,out current);
        return current==pid && IsWindowEnabled(owner) && Read(owner)==title &&
            PostMessage(owner,16,IntPtr.Zero,IntPtr.Zero);
    }
    public static void NextChoice(int pid, string title) {
        IntPtr dlg = IntPtr.Zero;
        EnumWindows(delegate(IntPtr h, IntPtr arg) {
            int own; GetWindowThreadProcessId(h,out own);
            if (own==pid && IsWindowVisible(h) && Read(h)==title) dlg=h;
            return true;
        },IntPtr.Zero);
        if (dlg==IntPtr.Zero) throw new Exception("Expected test dialog " + title);
        if (!PostMessage(dlg,256,(IntPtr)40,(IntPtr)1) || !PostMessage(dlg,257,(IntPtr)40,(IntPtr)1))
            throw new Exception("Cannot move test selection");
    }
    public static bool ChooseCurrent(int pid,string title,string proposal,string path) {
        // Reacquire only the unique, enabled native picker for this test process.
        IntPtr dlg=IntPtr.Zero;
        int count=0;
        EnumWindows(delegate(IntPtr h, IntPtr arg) {
            if (Owned(h,pid,"#32770") && IsWindowEnabled(h) && Read(h)==title) {
                dlg=h;
                count++;
            }
            return true;
        },IntPtr.Zero);
        return count==1 && IsWindowEnabled(dlg) && Choose(dlg,pid,title,proposal,path);
    }
    public static bool Choose(IntPtr dlg,int pid,string title,string proposal,string path) {
        if(!Owned(dlg,pid,"#32770") || Read(dlg)!=title) return false;
        bool add = title=="Append pages from PDF" || title=="Insert pages from PDF";
        bool folder = title=="Choose a parent folder for the new PDFs";
        IntPtr input=IntPtr.Zero,ok=IntPtr.Zero;
        int fields=0,buttons=0;
        EnumChildWindows(dlg,delegate(IntPtr h,IntPtr arg) {
            if(Owned(h,pid,"Edit")) {
                string value=Read(h);
                bool isField = add || folder ?
                    GetDlgCtrlID(h)==(folder ? 1152 : 1148) && (value=="" || (folder && (value=="profile" || value==path))) :
                    value==proposal || value==System.IO.Path.GetFileNameWithoutExtension(proposal);
                if(isField) {input=h;fields++;}
            }
            if(Owned(h,pid,"Button") && GetDlgCtrlID(h)==1) {ok=h;buttons++;}
            return true;
        },IntPtr.Zero);
        if(fields!=1 || buttons!=1 || !Owned(input,pid,"Edit")) return false;
        SendMessage(input,12,IntPtr.Zero,new StringBuilder(path));
        if(Read(input)!=path || (add && !System.IO.File.Exists(path)) ||
           (folder && !System.IO.Directory.Exists(path)) ||
           (!add && !folder && (System.IO.File.Exists(path)||System.IO.Directory.Exists(path))))
            throw new Exception("Unexpected or occupied test path");
        if(!Owned(ok,pid,"Button") || !PostMessage(ok,245,IntPtr.Zero,IntPtr.Zero))
            throw new Exception("Could not activate the native picker");
        return true;
    }
}
"@
