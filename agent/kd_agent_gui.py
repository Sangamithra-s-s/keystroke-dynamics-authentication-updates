#!/usr/bin/env python3
"""Visible Tkinter control panel for the consent-based KD system-wide agent."""
import queue, subprocess, sys, threading, tkinter as tk, os, time
from tkinter import ttk, messagebox
from pathlib import Path
from urllib.parse import urlparse
# In source mode, scripts live beside this file. In a PyInstaller build, keep
# the companion engine executable beside the visible GUI executable.
FROZEN = bool(getattr(sys, "frozen", False))
BASE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
ENGINE = BASE / ("KD-Agent-Engine.exe" if FROZEN else "kd_agent.py")

class AgentGUI:
    def __init__(self, root):
        self.root=root; self.root.title("KD Continuous Authentication — Desktop Agent")
        self.root.geometry("680x610"); self.root.minsize(620,560)
        self.proc=None; self.lines=queue.Queue(); self.paused=False; self._stop_deadline=None; self._stop_forced=False; self._close_requested=False; self._build()
        self.root.after(150,self._poll); self.root.protocol("WM_DELETE_WINDOW",self.close)
    def _build(self):
        outer=ttk.Frame(self.root,padding=18); outer.pack(fill="both",expand=True)
        ttk.Label(outer,text="KD Continuous Authentication",font=("Segoe UI",18,"bold")).pack(anchor="w")
        ttk.Label(outer,text="System-wide typing rhythm protection").pack(anchor="w",pady=(2,14))
        form=ttk.LabelFrame(outer,text="Connection and sign-in",padding=12); form.pack(fill="x")
        self.server=tk.StringVar(value=os.environ.get("KD_BACKEND_URL", "https://keystroke-dynamics-authentication-wfuu.onrender.com")); self.username=tk.StringVar(); self.password=tk.StringVar()
        self.no_lock=tk.BooleanVar(value=False); self.consent=tk.BooleanVar(value=False)
        self._field(form,"Backend URL",self.server,0); self._field(form,"Username",self.username,1)
        ttk.Label(form,text="Password").grid(row=2,column=0,sticky="w",pady=5)
        ttk.Entry(form,textvariable=self.password,show="*",width=52).grid(row=2,column=1,sticky="ew",pady=5); form.columnconfigure(1,weight=1)
        privacy=ttk.LabelFrame(outer,text="Privacy and consent",padding=12); privacy.pack(fill="x",pady=(12,0))
        ttk.Label(privacy,text=("The agent observes key press/release timing across desktop applications. It sends only coarse key classes and timings; "
            "it does not send typed characters, words, passwords, window titles, URLs, screenshots or clipboard contents. "
            "It remains visible and can be stopped here."),wraplength=600,justify="left").pack(anchor="w")
        ttk.Checkbutton(privacy,text="I understand and consent to system-wide typing-rhythm monitoring on this computer.",variable=self.consent).pack(anchor="w",pady=(8,2))
        ttk.Checkbutton(privacy,text="Testing only: do not lock the workstation on high risk (re-authentication still applies).",variable=self.no_lock).pack(anchor="w")
        ttk.Label(privacy,text=("Pause collection before entering passwords or other sensitive information. The agent cannot identify password fields in other applications; "
            "when active, timing patterns from those fields would otherwise be included."),wraplength=600,justify="left").pack(anchor="w",pady=(6,0))
        controls=ttk.Frame(outer); controls.pack(fill="x",pady=12)
        self.start_btn=ttk.Button(controls,text="Start monitoring",command=self.start); self.start_btn.pack(side="left")
        self.pause_btn=ttk.Button(controls,text="Pause monitoring",command=self.toggle_pause,state="disabled"); self.pause_btn.pack(side="left",padx=8)
        self.stop_btn=ttk.Button(controls,text="Stop monitoring",command=self.stop,state="disabled"); self.stop_btn.pack(side="left")
        self.status=tk.StringVar(value="Stopped"); ttk.Label(controls,textvariable=self.status).pack(side="right")
        logs=ttk.LabelFrame(outer,text="Agent activity",padding=8); logs.pack(fill="both",expand=True)
        self.output=tk.Text(logs,height=12,wrap="word",state="disabled",bg="#101827",fg="#e7edf7",relief="flat"); self.output.pack(fill="both",expand=True)
    def _field(self,parent,label,var,row):
        ttk.Label(parent,text=label).grid(row=row,column=0,sticky="w",pady=5)
        ttk.Entry(parent,textvariable=var,width=52).grid(row=row,column=1,sticky="ew",pady=5)
    def log(self,line):
        self.output.configure(state="normal"); self.output.insert("end",line+"\n"); self.output.see("end"); self.output.configure(state="disabled")
    def start(self):
        if self.proc and self.proc.poll() is None: return
        if not self.consent.get(): messagebox.showwarning("Consent required","Confirm consent before starting the system-wide agent."); return
        server=self.server.get().strip().rstrip("/"); parsed=urlparse(server)
        if not parsed.scheme or not parsed.netloc: messagebox.showerror("Invalid backend URL","Enter the complete backend URL, including https://."); return
        if parsed.scheme!="https" and parsed.hostname not in {"localhost","127.0.0.1","::1"}: messagebox.showerror("HTTPS required","Remote backend connections must use HTTPS."); return
        if not self.username.get().strip() or not self.password.get(): messagebox.showerror("Sign-in required","Enter your username and password."); return
        if not ENGINE.is_file():
            messagebox.showerror(
                "Agent engine not found",
                f"Could not find {ENGINE.name}. Keep it in the same folder as this control panel, "
                "or run install_windows.bat and start_windows.bat.",
            )
            return
        cmd = ([str(ENGINE)] if FROZEN else [sys.executable, str(ENGINE)]) + [
            "--server", server, "--username", self.username.get().strip(),
            "--yes", "--password-stdin", "--control-stdin",
        ]
        if self.no_lock.get(): cmd.append("--no-lock")
        try:
            proc=subprocess.Popen(cmd,cwd=str(BASE),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,creationflags=getattr(subprocess,"CREATE_NEW_PROCESS_GROUP",0))
            # Send the password only through the child's private stdin pipe; never put it in command-line arguments.
            proc.stdin.write(self.password.get()+"\n"); proc.stdin.flush()
            self.password.set("")
            self.proc=proc
        except Exception as exc:
            self.proc=None
            self.password.set("")
            messagebox.showerror("Could not start",str(exc))
            return
        self.paused=False
        self.start_btn.configure(state="disabled"); self.pause_btn.configure(state="normal",text="Pause monitoring"); self.stop_btn.configure(state="normal"); self.status.set("Starting / connecting…")
        threading.Thread(target=self._read_output,daemon=True).start()
    def _read_output(self):
        proc=self.proc
        try:
            for line in proc.stdout: self.lines.put(line.rstrip())
        except Exception as exc: self.lines.put(f"Output reader stopped: {type(exc).__name__}")
    def _poll(self):
        while not self.lines.empty(): self.log(self.lines.get())
        if self.proc:
            code=self.proc.poll()
            if code is None: self.status.set("Paused" if self.paused else "Running")
            else:
                self.status.set(f"Stopped (exit {code})"); self.start_btn.configure(state="normal"); self.pause_btn.configure(state="disabled",text="Pause monitoring"); self.stop_btn.configure(state="disabled"); self.proc=None; self.paused=False; self._stop_deadline=None; self._stop_forced=False
                if self._close_requested:
                    self.root.destroy()
                    return
            if self.proc and self.proc.poll() is None and self._stop_deadline is not None and time.monotonic() >= self._stop_deadline:
                if not self._stop_forced:
                    self.log("Agent did not stop gracefully; requesting process termination.")
                    try: self.proc.terminate()
                    except OSError: pass
                    self._stop_forced=True; self._stop_deadline=time.monotonic()+3.0
                else:
                    self.log("Agent is still running; forcing process exit to prevent an orphaned monitor.")
                    try: self.proc.kill()
                    except OSError: pass
                    self._stop_deadline=time.monotonic()+1.0
        self.root.after(150,self._poll)
    def toggle_pause(self):
        if not self.proc or self.proc.poll() is not None or not self.proc.stdin:
            return
        command = "RESUME\n" if self.paused else "PAUSE\n"
        try:
            self.proc.stdin.write(command); self.proc.stdin.flush()
            self.paused = not self.paused
            self.pause_btn.configure(text="Resume monitoring" if self.paused else "Pause monitoring")
            self.status.set("Paused" if self.paused else "Running")
        except (BrokenPipeError, OSError):
            self.status.set("Agent control unavailable")
    def stop(self):
        if self.proc and self.proc.poll() is None:
            if self._stop_deadline is not None:
                return
            self.status.set("Stopping…")
            self._stop_deadline=time.monotonic()+12.0
            try:
                if self.proc.stdin:
                    self.proc.stdin.write("STOP\n"); self.proc.stdin.flush()
                else:
                    self.proc.terminate()
            except (BrokenPipeError, OSError):
                try: self.proc.terminate()
                except OSError: pass
    def close(self):
        if self.proc and self.proc.poll() is None:
            if not messagebox.askyesno("Stop agent?","Monitoring is active. Stop it and close the control panel?"):
                return
            self._close_requested=True
            self.stop()
            self.status.set("Waiting for the agent to stop safely…")
            return
        self.root.destroy()
if __name__=="__main__":
    root=tk.Tk(); AgentGUI(root); root.mainloop()
