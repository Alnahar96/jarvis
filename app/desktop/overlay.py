"""Always-on-top "JARVIS is controlling the computer" indicator with a STOP button.

Runs as a separate process (python -m app.desktop.overlay) so it stays responsive even if automation hangs.
Clicking STOP (or pressing Esc while it has focus) prints STOP and exits with code 3; the parent process then
latches the emergency stop. Uses only tkinter from the standard library.
"""

from __future__ import annotations

import sys


def main() -> int:
    try:
        import tkinter as tk
    except ImportError:
        return 2
    label = sys.argv[1] if len(sys.argv) > 1 else "JARVIS is controlling this computer"
    root = tk.Tk()
    root.title("JARVIS control indicator")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    try:
        root.attributes("-alpha", 0.92)
    except tk.TclError:
        pass
    width = 520
    x = max(0, (root.winfo_screenwidth() - width) // 2)
    root.geometry(f"{width}x44+{x}+6")
    frame = tk.Frame(root, bg="#7f1d1d", padx=10, pady=6)
    frame.pack(fill="both", expand=True)
    tk.Label(frame, text="● " + label, fg="white", bg="#7f1d1d", font=("Segoe UI", 11, "bold")).pack(side="left")

    def stop(_event: object = None) -> None:
        print("STOP", flush=True)
        root.destroy()
        sys.exit(3)

    tk.Button(frame, text="STOP", command=stop, bg="#ef4444", fg="white", activebackground="#dc2626",
              font=("Segoe UI", 10, "bold"), relief="flat", padx=12).pack(side="right")
    root.bind("<Escape>", stop)
    print("READY", flush=True)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
