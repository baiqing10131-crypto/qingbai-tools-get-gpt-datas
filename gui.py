"""Small Chinese desktop front end. All operations delegate to codex_data safety guards."""
import contextlib
import datetime
import io
import json
from fs_paths import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import traceback
import codex_data as core

BASE = Path(__file__).resolve().parent

class QueueWriter(io.TextIOBase):
    def __init__(self,q): self.q=q
    def write(self,text):
        self.q.put(('log',text))
        return len(text)
    def flush(self): pass

class App:
    def __init__(self,root):
        self.root=root
        root.title('清柏 · Codex 本地记录备份')
        root.geometry('1000x760'); root.minsize(820,640)
        self.events=queue.Queue(); self.buttons=[]
        frame=ttk.Frame(root,padding=18);frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='先备份，再在新目录演练恢复',font=('Microsoft YaHei UI',17,'bold')).pack(anchor='w')
        ttk.Label(frame,text='源数据只读；禁止覆盖现有 Codex 目录。全程本地运行，不上传资料。').pack(anchor='w',pady=(6,14))
        self.source=tk.StringVar(value='自动发现本机 Codex 与 Cockpit 实例')
        self.bundle=tk.StringVar(value=self.latest_bundle())
        self.target=tk.StringVar(value=str(BASE/'restore-tests'/('test-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))))
        self.account=tk.StringVar(value=str(Path.home()/'.codex'/core.GLOBAL))
        self.profile=tk.StringVar();self._profile_ids=[];self._profiles_bundle=None
        form=ttk.Frame(frame);form.pack(fill='x')
        self.row(form,0,'数据来源',self.source,lambda:self.choose_dir(self.source))
        bundle_entry=self.row(form,1,'备份目录',self.bundle,lambda:self.choose_dir(self.bundle))
        bundle_entry.bind('<FocusOut>',lambda event:self.refresh_profiles())
        ttk.Label(form,text='恢复来源',width=18).grid(row=2,column=0,sticky='w',pady=4)
        self.profile_choice=ttk.Combobox(form,textvariable=self.profile,state='readonly')
        self.profile_choice.grid(row=2,column=1,columnspan=2,sticky='ew',padx=5)
        self.row(form,3,'全新测试目录',self.target,lambda:self.choose_new(self.target))
        self.row(form,4,'本机账号视图文件',self.account,lambda:self.choose_file(self.account))
        ttk.Label(frame,text='换电脑后：先正常登录个人账号并退出 Codex，再选它的账号视图文件（不是 auth.json）。',wraplength=930).pack(anchor='w',pady=(8,6))
        actions=ttk.Frame(frame);actions.pack(fill='x',pady=8)
        for label,command in [('① 盘点本机',self.scan),('② 导出新备份',self.export),('③ 深度校验',self.verify),('④ 打包 ZIP',self.pack),('恢复预览',self.preview),('恢复到新目录',self.restore),('解开 ZIP',self.unpack)]:
            b=ttk.Button(actions,text=label,command=command);b.pack(side='left',padx=(0,7));self.buttons.append(b)
        ttk.Label(frame,text='项目路径映射（可选）：旧电脑路径=这台电脑路径',font=('Microsoft YaHei UI',11,'bold')).pack(anchor='w',pady=(5,3))
        ttk.Label(frame,text='例如 E:\\work_code=D:\\work_code。只填写确实改变位置的项目目录；这与账号视图读取错误无关。').pack(anchor='w')
        self.maps=tk.Text(frame,height=3,wrap='none');self.maps.pack(fill='x')
        self.status=tk.StringVar(value='就绪。现有记录不会被改写。')
        ttk.Label(frame,textvariable=self.status).pack(anchor='w',pady=8)
        logframe=ttk.Frame(frame);logframe.pack(fill='both',expand=True)
        self.log=tk.Text(logframe,wrap='word',state='disabled');self.log.pack(side='left',fill='both',expand=True)
        bar=ttk.Scrollbar(logframe,command=self.log.yview);bar.pack(side='right',fill='y');self.log.configure(yscrollcommand=bar.set)
        ttk.Label(frame,text='“恢复成功”只表示副本校验通过；另一台电脑实际打开历史后，才能验收应用恢复。').pack(anchor='w',pady=(10,0))
        self.refresh_profiles()
        root.after(100,self.drain)
    def row(self,parent,n,label,var,browse):
        ttk.Label(parent,text=label,width=18).grid(row=n,column=0,sticky='w',pady=4)
        entry=ttk.Entry(parent,textvariable=var);entry.grid(row=n,column=1,sticky='ew',padx=5)
        ttk.Button(parent,text='选择…',command=browse).grid(row=n,column=2)
        parent.columnconfigure(1,weight=1)
        return entry
    def latest_bundle(self):
        candidates=sorted((BASE/'exports').glob('*/manifest.json')) if (BASE/'exports').exists() else []
        return str(candidates[-1].parent) if candidates else ''
    def choose_dir(self,var):
        value=filedialog.askdirectory()
        if value:
            var.set(value)
            if var is self.bundle:self.refresh_profiles()
    def refresh_profiles(self):
        value=self.bundle.get().strip()
        bundle=str(Path(value).resolve()) if value else ''
        previous=None
        index=self.profile_choice.current()
        if bundle==self._profiles_bundle and 0<=index<len(self._profile_ids):
            previous=self._profile_ids[index]
        self._profiles_bundle=bundle
        profiles=[]
        try:
            manifest=core.load(Path(bundle)/'manifest.json') if bundle else {}
            if isinstance(manifest,dict) and manifest.get('format')==core.FORMAT and manifest.get('status')=='complete':
                profiles=[p for p in manifest.get('profiles',[]) if isinstance(p,dict) and isinstance(p.get('id'),str)]
        except (OSError,ValueError):
            pass
        self._profile_ids=[p['id'] for p in profiles]
        labels=[p['id']+' | '+p.get('source_home','') for p in profiles]
        self.profile_choice.configure(values=labels)
        self.profile.set('')
        if previous in self._profile_ids:
            self.profile_choice.current(self._profile_ids.index(previous))
        elif len(profiles)==1:
            self.profile_choice.current(0)
    def use_bundle(self,result):
        self.bundle.set(result['bundle']);self.refresh_profiles()
    def select_profile(self,profile_id):
        self.refresh_profiles()
        if profile_id not in self._profile_ids:
            raise core.DataError('未找到指定恢复来源：'+profile_id)
        self.profile_choice.current(self._profile_ids.index(profile_id))
    def choose_new(self,var):
        value=filedialog.asksaveasfilename(title='输入尚不存在的目录名',initialfile='codex-restore-test')
        if value:var.set(value)
    def choose_file(self,var):
        value=filedialog.askopenfilename(filetypes=[('JSON 文件','*.json'),('全部','*')])
        if value:var.set(value)
    def mapping(self):
        result=[]
        for line in self.maps.get('1.0','end').splitlines():
            if not line.strip():continue
            if '=' not in line:raise core.DataError('路径映射需要用等号分隔')
            old,new=line.split('=',1)
            if not old.strip() or not Path(new.strip()).is_absolute():raise core.DataError('新项目路径必须是绝对路径')
            result.append((old.strip(),new.strip()))
        return result
    def sources(self):
        value=self.source.get().strip()
        return core.discover() if value.startswith('自动发现') else [Path(value)]
    def task(self,label,fn,on_done=None):
        for button in self.buttons:button.configure(state='disabled')
        self.status.set(label+'，请稍候…')
        def work():
            try:
                with contextlib.redirect_stdout(QueueWriter(self.events)):
                    result=fn()
                self.events.put(('done',(label,result,on_done)))
            except Exception as error:
                self.events.put(('error',(str(error),traceback.format_exc())))
        threading.Thread(target=work,daemon=True).start()
    def drain(self):
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='log':self.append(value)
                else:
                    for button in self.buttons:button.configure(state='normal')
                    if kind=='done':
                        label,result,callback=value
                        self.status.set(label+'完成。')
                        self.append(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
                        if callback:callback(result)
                    else:
                        message,detail=value;self.status.set('已停止，源数据未修改。')
                        self.append(detail+'\n');messagebox.showerror('操作已停止',message)
        except queue.Empty:pass
        self.root.after(100,self.drain)
    def append(self,text):
        self.log.configure(state='normal');self.log.insert('end',text);self.log.see('end');self.log.configure(state='disabled')
    def scan(self):
        homes=self.sources();self.task('盘点',lambda:[core.scan(h) for h in homes])
    def export(self):
        homes=self.sources();out=BASE/'exports'/('local-all-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
        self.task('导出',lambda:core.export(homes,out),self.use_bundle)
    def verify(self):
        bundle=self.bundle.get();self.task('深度校验',lambda:{'checksums':core.verify(bundle),'history':core.deep_verify(bundle)})
    def pack(self):
        bundle=Path(self.bundle.get());out=bundle.with_name(bundle.name+'-'+datetime.datetime.now().strftime('%H%M%S')+'.zip')
        self.task('打包',lambda:core.pack(bundle,out))
    def options(self):
        self.refresh_profiles()
        index=self.profile_choice.current()
        if len(self._profile_ids)>1 and index<0:
            raise core.DataError('这份备份有多个数据目录，请先在“恢复来源”中选择本次要恢复的目录。')
        profile_id=self._profile_ids[index] if 0<=index<len(self._profile_ids) else None
        return (self.bundle.get(),self.target.get(),profile_id,self.account.get(),self.mapping())
    def preview(self):
        try:args=self.options()
        except core.DataError as e:messagebox.showerror('恢复参数',str(e));return
        self.task('恢复预览',lambda:core.restore_preview(*args)[0],self.preview_finished)
    def preview_finished(self,result):
        if result.get('unresolved_assignment_conflicts'):
            self.status.set('预览完成；项目归属仍有歧义，暂不能恢复，请先核对下方冲突项目。')
        elif not result.get('can_restore'):
            self.status.set('预览完成；暂不能恢复：'+result['account_state']['message'])
        elif result.get('resolved_assignment_conflicts'):
            self.status.set('预览完成；已根据保存的账号分组和工作区证据确认 '+str(len(result['resolved_assignment_conflicts']))+' 处项目归属。')
    def restore(self):
        try:args=self.options()
        except core.DataError as e:messagebox.showerror('恢复参数',str(e));return
        self.task('新目录恢复',lambda:core.restore(*args))
    def unpack(self):
        archive=filedialog.askopenfilename(filetypes=[('ZIP 备份','*.zip')])
        if not archive:return
        out=BASE/'exports'/('unpacked-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S'))
        self.task('解开并校验',lambda:core.unpack(archive,out),self.use_bundle)

if __name__=='__main__':
    root=tk.Tk();App(root);root.mainloop()
