"""Offline synthetic Tk/Aqua event-loop probe. Run against the checked-out grader."""
import collections
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

def parent():
    for mode in ('hidden-update','ready-loop','visible-loop','hidden-loop','visible-update','frame-loop'):
        print('::group::' + mode, flush=True)
        with tempfile.TemporaryDirectory() as folder:
            f=Path(folder)/'sample.txt'
            child=subprocess.Popen([sys.executable,'-u',__file__,mode])
            try:
                rc=child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                print('OS watchdog: taking one-second process sample',flush=True)
                if platform.system()=='Darwin':
                    subprocess.run(['/usr/bin/sample',str(child.pid),'1','4','-file',str(f)],timeout=8)
                    if f.exists():
                        body=f.read_text(errors='replace')
                        lo=body.find('Call graph:'); print(body[lo:lo+8000],flush=True)
                child.kill();rc=child.wait()
            print(mode,'exit',rc,flush=True)
        print('::endgroup::',flush=True)

def run(mode):
    import tkinter as tk
    from tkinter import messagebox,ttk
    from nonsul_review.grading.app import GradingDesk
    events=collections.Counter();errors=[]
    def event(e):
        widget=str(e.widget)
        events[(str(e.type),widget)]+=1
    def dump(what):
        print(what,'maps',[root.winfo_ismapped(),dialog.window.winfo_ismapped(),pane.winfo_ismapped()],
              'queue',len(root.tk.call('after','info')),'events',events.most_common(5),'errors',errors,flush=True)
    def exception(typ,exc,tb):
        errors.append((str(typ.__name__),str(exc)[:100]))
        print('Callback exception',errors,flush=True)
    root=tk.Tk(); root.report_callback_exception=exception
    if mode.startswith('hidden'):root.withdraw()
    original=root.tk.call
    # Log any native Tcl/Tk message box as well as Python-initiated ones.
    def box(*args):
        print('NATIVE MESSAGE BOX',str(args)[:460],flush=True)
        raise RuntimeError('Unexpected dialog')
    root.tk.call('rename','tk_messageBox','_original_diagnostic_tk_messageBox')
    root.createcommand('tk_messageBox',box)
    desk=GradingDesk(root)
    if mode=='frame-loop':
        from nonsul_review.grading import answer_mapping_ui
        class EqualFrame(ttk.Frame):
            def __init__(self, master, orient=None): super().__init__(master); self.i=0
            def add(self, child, weight=1):
                self.columnconfigure(self.i,weight=1,uniform='body');self.rowconfigure(0,weight=1)
                child.grid(row=0,column=self.i,sticky='nsew');self.i+=1
        # Only AnswerMappingPane's new Panedwindow construction is replaced.
        answer_mapping_ui.ttk.Panedwindow=EqualFrame
    if mode=='ready-loop':
        root.after(220,root.quit)
        root.mainloop()
        print("owner has drawn",root.winfo_ismapped(),flush=True)
    dialog=desk.exam.auto_class()
    entries=[]
    for first,name in ((1,'Sample A'),(3,'Sample B')):
        pages=[{'number':n,'text':'Sample text','source':'local_text'} for n in (first,first+1)]
        entries.append({'name':name,'source_documents':[{'pages':pages}],'reviewed_exam':{'questions':[{'id':'Q1','answer':'sample','answer_pages':[first,first+1]}]}})
    dialog.finished({'issues':[],'summary':{},'workspace':{'students':entries}})
    pane=dialog.mapping
    dialog.tabs.select(pane)
    for pattern in ('<Configure>','<Map>','<Expose>'):root.bind_all(pattern,event,add='+')
    dump('before-loop')
    for delay in (100,500,1000,2500):
        root.after(delay,lambda d=delay:dump(f'timer {d}ms'))
    root.after_idle(lambda:dump('idle callback'))
    if mode.endswith('update'):
        root.update()
    else:
        def confirm():
            dump('mainloop responsive')
            pane.page.set('2쪽');pane.render();assert pane.current_page==2
            pane.student.set('Sample B');pane.select_student();assert pane.current_page==3
            assert pane.answer.get('1.0','end').strip()=='sample'
            root.after(50,root.quit)
        root.after(700,confirm)
        root.mainloop()
    dump('returned')
    root.destroy()

if __name__=='__main__':
    parent() if len(sys.argv)==1 else run(sys.argv[1])
