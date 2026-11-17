"""Chinese step-by-step desktop UI; all data operations use core safety guards."""
import contextlib
import io
import json
import os
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import traceback
from fs_paths import Path
import codex_data as core
import ui_support as ui
import app_icon
import default_restore as default_core

BASE=Path(__file__).resolve().parent


class QueueWriter(io.TextIOBase):
    def __init__(self,q):self.q=q
    def write(self,text):
        self.q.put(('log',text))
        return len(text)
    def flush(self):pass


class App:
    def __init__(self,root,settings_path=None,workspace_dir=None,auto_discover=True):
        self.root=root;self.events=queue.Queue();self.buttons=[];self.inputs=[]
        self.busy=False;self._last_preview=None;self._after=None
        self._profile_ids=[];self._profiles_bundle=None;self._profiles=[]
        self._sources={};self._accounts=[];self._mapping_rows=[];self._last_zip=None
        self.settings_path=Path(settings_path) if settings_path is not None else ui.settings_file()
        warning=''
        try:work=Path(workspace_dir) if workspace_dir is not None else ui.read_workspace(self.settings_path)
        except core.DataError as e:work=ui.default_workspace();warning=str(e)
        self.restore_mode=tk.StringVar(value='new')
        self._new_target=None;self._new_account=None;self._default_marker=None
        self.workspace=tk.StringVar(value=str(work.resolve()))
        self.bundle=tk.StringVar(value=self.latest_bundle())
        self.target=tk.StringVar(value=str(ui.new_output(self.paths()['restored'],'codex')))
        self.account=tk.StringVar(value=str(Path.home()/'.codex'/core.GLOBAL))
        self.account_choice=tk.StringVar();self.profile=tk.StringVar()
        self.mapping_enabled=tk.BooleanVar(value=False);self.old_path=tk.StringVar();self.new_path=tk.StringVar()
        self.status=tk.StringVar(value='就绪。先选择工作目录，再进入备份或恢复。')
        self.zip_hint=tk.StringVar();self.backup_hint=tk.StringVar();self.profile_hint=tk.StringVar();self.restore_hint=tk.StringVar()
        self.profile_single=tk.StringVar(value='请先选择一份完整备份。')
        self.account_path=tk.StringVar();self.advanced=tk.BooleanVar(value=False)
        app_icon.install(root,BASE)
        root.title('清柏 · Codex 本地记录备份');root.geometry('1120x900');root.minsize(960,720)
        self.frame=ttk.Frame(root,padding=14);self.frame.pack(fill='both',expand=True)
        header=ttk.Frame(self.frame);header.pack(fill='x')
        ttk.Label(header,text='Codex 本地记录备份与恢复',font=('Microsoft YaHei UI',17,'bold')).pack(side='left')
        ttk.Label(header,text='  '+core.VERSION).pack(side='left')
        self.button(header,'详细操作手册',self.show_manual,locked=False).pack(side='right')
        ttk.Label(self.frame,text='本地备份与恢复；可选新目录演练或离线迁入默认实例，原默认数据保留回退副本。').pack(anchor='w',pady=(4,8))
        workbox=ttk.LabelFrame(self.frame,text='工作目录 · 升级工具后继续使用',padding=8);workbox.pack(fill='x')
        self.entry(workbox,self.workspace,readonly=True).pack(side='left',fill='x',expand=True)
        self.button(workbox,'更改…',self.choose_workspace).pack(side='left',padx=5)
        self.button(workbox,'打开文件夹',lambda:self.open_folder(self.workspace.get()),locked=False).pack(side='left')
        self.pages=ttk.Notebook(self.frame);self.pages.pack(fill='both',expand=True,pady=8)
        backup=self.page('备份');restore=self.page('恢复')
        self.build_backup(backup);self.build_restore(restore)
        resultbar=ttk.Frame(self.frame);resultbar.pack(fill='x')
        ttk.Label(resultbar,textvariable=self.status,wraplength=1000).pack(side='left',fill='x',expand=True)
        self.progress=ttk.Progressbar(resultbar,mode='indeterminate',length=130);self.progress.pack(side='right')
        self.results=ttk.Notebook(self.frame);self.results.pack(fill='both',pady=(6,0))
        self.friendly=self.result_text('操作结果',9);self.log=self.result_text('原始详情',9)
        self.bundle.trace_add('write',lambda *_:self.bundle_changed())
        for v in (self.target,self.account,self.profile,self.mapping_enabled,self.old_path,self.new_path,self.restore_mode):v.trace_add('write',lambda *_:self.invalidate_preview())
        self.account.trace_add('write',lambda *_:self.refresh_hints())
        self.refresh_profiles();self.refresh_hints()
        if auto_discover:self.refresh_sources()
        if warning:self.set_friendly(warning)
        else:self.set_friendly('备份：自动发现后默认勾选全部来源，请先盘点并确认。\n恢复：先选择备份，再按步骤设置目标账号和恢复目录。\n旧工具目录中的备份可手动选择，程序不会自动搬动已有文件。')
        root.protocol('WM_DELETE_WINDOW',self.close)
        self._after=root.after(100,self.drain)
        root.bind('<Destroy>',self.on_destroy,add='+')

    def mode_changed(self):
        if self.restore_mode.get()=='default':
            if Path(self.target.get()).resolve()!=default_core.default_home().resolve():
                self._new_target=self.target.get();self._new_account=self.account.get()
            self.target.set(str(default_core.default_home()));self.account.set(str(default_core.default_home()/core.GLOBAL))
            self.target_editor.configure(state='readonly');self.account_combo.state(['disabled']);self.restore_button.configure(text='迁入默认实例')
            self.account_choice.set('默认实例（保留本机当前登录）')
        else:
            if self._new_target:self.target.set(self._new_target)
            if self._new_account:self.account.set(self._new_account)
            self.target_editor.configure(state='normal');self.account_combo.state(['!disabled']);self.refresh_accounts();self.restore_button.configure(text='恢复到新目录')
        self.invalidate_preview();self.refresh_hints()
    def paths(self):return ui.workspace_paths(self.workspace.get())
    def button(self,parent,text,command,locked=True):
        b=ttk.Button(parent,text=text,command=command)
        if locked:self.buttons.append(b)
        return b
    def entry(self,parent,var,readonly=False,width=None):
        e=ttk.Entry(parent,textvariable=var,width=width,state='readonly' if readonly else 'normal')
        self.inputs.append(e);return e
    def note(self,parent,text):ttk.Label(parent,text=text,wraplength=890,foreground='#555555').pack(anchor='w',pady=(4,2))
    def step(self,parent,title,help_text=None):
        box=ttk.LabelFrame(parent,text=title,padding=8);box.pack(fill='x',pady=(0,7))
        if help_text:self.note(box,help_text)
        return box
    def page(self,title):
        outer=ttk.Frame(self.pages);self.pages.add(outer,text=title)
        canvas=tk.Canvas(outer,highlightthickness=0);bar=ttk.Scrollbar(outer,orient='vertical',command=canvas.yview)
        bar.pack(side='right',fill='y');canvas.pack(side='left',fill='both',expand=True);canvas.configure(yscrollcommand=bar.set)
        inside=ttk.Frame(canvas,padding=(0,0,8,0));window=canvas.create_window((0,0),window=inside,anchor='nw')
        inside.bind('<Configure>',lambda e:canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',lambda e:canvas.itemconfigure(window,width=e.width))
        def wheel(event):
            widget=event.widget
            if isinstance(widget,(tk.Text,ttk.Treeview,ttk.Combobox)):return
            while widget is not None:
                if widget is outer:
                    canvas.yview_scroll(int(-event.delta/120),'units');return 'break'
                widget=getattr(widget,'master',None)
        self.root.bind('<MouseWheel>',wheel,add='+')
        return inside
    def result_text(self,title,height):
        frame=ttk.Frame(self.results);self.results.add(frame,text=title)
        text=tk.Text(frame,height=height,wrap='word',state='disabled',font=('Microsoft YaHei UI',10))
        text.pack(side='left',fill='both',expand=True)
        bar=ttk.Scrollbar(frame,command=text.yview);bar.pack(side='right',fill='y');text.configure(yscrollcommand=bar.set)
        return text
    def path_row(self,parent,var,command):
        row=ttk.Frame(parent);row.pack(fill='x',pady=3)
        self.entry(row,var).pack(side='left',fill='x',expand=True)
        self.button(row,'选择…',command).pack(side='left',padx=(6,0));return row

    def build_backup(self,parent):
        box=self.step(parent,'① 选择要备份的数据','自动发现默认实例、当前 CODEX_HOME 和 Cockpit 登记的实例。默认勾选全部；同一目录只列一次。')
        row=ttk.Frame(box);row.pack(fill='x')
        for text,fn in [('重新发现',self.refresh_sources),('手动添加目录',self.add_source),('全选',lambda:self.select_sources(True)),('全不选',lambda:self.select_sources(False))]:self.button(row,text,fn).pack(side='left',padx=(0,5))
        cols=('selected','name','path','projects','chats','archived')
        self.sources_tree=ttk.Treeview(box,columns=cols,show='headings',height=4,selectmode='browse')
        for name,title,width in zip(cols,('备份','实例','完整数据目录','项目','主要聊天','其中归档'),(45,110,460,65,75,75)):
            self.sources_tree.heading(name,text=title);self.sources_tree.column(name,width=width,minwidth=40,stretch=name=='path')
        self.sources_tree.pack(fill='x',pady=5);self.sources_tree.bind('<Button-1>',self.toggle_source)
        self.sources_tree.bind('<space>',self.toggle_source_key)
        self.note(box,'这里选的是数据目录，不是账号。同一目录内各账号留下的本地记录一起备份；未下载的云端记录不在范围内。')
        box=self.step(parent,'② 盘点并确认','查看各来源的项目和聊天数量。归档包含在主要聊天中；多个目录可能保存相同记录，数量不直接相加去重。')
        self.button(box,'盘点所选来源',self.scan).pack(anchor='w')
        box=self.step(parent,'③ 导出并校验','请先保存工作并退出相关 Codex 实例，避免备份过程中继续写入。每次导出创建独立备份。')
        row=ttk.Frame(box);row.pack(fill='x')
        self.button(row,'导出并校验',self.export).pack(side='left')
        self.button(row,'选择已有备份',self.choose_bundle).pack(side='left',padx=6)
        self.button(row,'重新校验所选备份',self.verify).pack(side='left',padx=6)
        ttk.Label(box,textvariable=self.backup_hint,wraplength=890).pack(anchor='w',pady=4)
        box=self.step(parent,'④ 打包并保存','同一份备份再次打包时，先校验并使用已有 ZIP。需要额外副本时选择“另打包一份”。')
        row=ttk.Frame(box);row.pack(fill='x')
        self.button(row,'打包 ZIP／使用已有 ZIP',self.pack).pack(side='left')
        self.button(row,'另打包一份',lambda:self.pack(force=True)).pack(side='left',padx=6)
        self.button(row,'打开 ZIP 所在文件夹',self.open_archives,locked=False).pack(side='left')
        ttk.Label(box,textvariable=self.zip_hint,wraplength=890).pack(anchor='w',pady=4)

    def build_restore(self,parent):
        modebox=self.step(parent,'恢复方式','新目录用于演练；默认实例模式需要完全退出客户端和 Cockpit，并保留整个原默认目录作为回退副本。')
        for text,value in [('恢复到新目录（演练）','new'),('恢复到默认实例（直接正常启动客户端）','default')]:
            control=ttk.Radiobutton(modebox,text=text,value=value,variable=self.restore_mode,command=self.mode_changed)
            control.pack(anchor='w');self.inputs.append(control)
        box=self.step(parent,'① 选择备份','选择数据备份 ZIP，或直接选择已经解包、包含 manifest.json 的备份目录。')
        self.path_row(box,self.bundle,lambda:self.choose_bundle())
        self.button(box,'选择 ZIP 并解包校验',self.unpack).pack(anchor='w')
        box=self.step(parent,'② 选择备份中的实例','这里展示所选备份实际保存的来源，和当前电脑发现的实例列表不同。一次恢复一个来源，不自动合并多个目录。')
        self.profile_label=ttk.Label(box,textvariable=self.profile_single,wraplength=890);self.profile_label.pack(anchor='w')
        self.profile_choice=ttk.Combobox(box,textvariable=self.profile,state='readonly');self.inputs.append(self.profile_choice)
        self.profile_stats=ttk.Label(box,textvariable=self.profile_hint,wraplength=890)
        self.profile_stats.pack(anchor='w',pady=3)
        box=self.step(parent,'③ 从已登录的实例读取目标账号信息','选择当前已登录了目标个人账号的实例。工具只读取它的账号视图标记，不读取登录令牌。恢复数据仍写到第④步的新目录，不写入这里选中的旧实例；后续在 Cockpit 绑定同一个个人账号。')
        row=ttk.Frame(box);row.pack(fill='x')
        self.account_combo=ttk.Combobox(row,textvariable=self.account_choice,state='readonly');self.inputs.append(self.account_combo)
        self.account_combo.pack(side='left',fill='x',expand=True);self.account_combo.bind('<<ComboboxSelected>>',self.account_selected)
        self.button(row,'刷新实例',self.refresh_accounts).pack(side='left',padx=5)
        self.button(row,'高级：选择视图文件',self.toggle_advanced).pack(side='left')
        self.advanced_row=ttk.Frame(box)
        self.path_row(self.advanced_row,self.account,self.choose_account)
        ttk.Label(box,textvariable=self.account_path,wraplength=890).pack(anchor='w',pady=3)
        box=self.step(parent,'④ 设置恢复后的数据目录','新目录模式：选择尚不存在的新路径。默认实例模式：固定使用本机 .codex，迁移前自动保留整个原目录作为回退副本。')
        target_row=self.path_row(box,self.target,self.choose_target)
        self.target_editor=target_row.winfo_children()[0]
        ttk.Label(box,textvariable=self.restore_hint,wraplength=890,foreground='#555555').pack(anchor='w')
        box=self.step(parent,'⑤ 项目代码位置是否改变','代码位置没变，或暂时只查看聊天时，不用填写。路径映射只更新项目的代码位置，不搬代码、不补聊天。')
        checkbox=ttk.Checkbutton(box,text='代码位置改变，需要填写旧路径和新路径',variable=self.mapping_enabled,command=self.show_mapping)
        checkbox.pack(anchor='w');self.inputs.append(checkbox)
        self.mapping_box=ttk.Frame(box)
        row=ttk.Frame(self.mapping_box);row.pack(fill='x')
        ttk.Label(row,text='旧路径').pack(side='left');self.entry(row,self.old_path).pack(side='left',fill='x',expand=True,padx=4)
        ttk.Label(row,text='新路径').pack(side='left');self.entry(row,self.new_path).pack(side='left',fill='x',expand=True,padx=4)
        self.button(row,'添加',self.add_mapping).pack(side='left')
        self.mapping_tree=ttk.Treeview(self.mapping_box,columns=('old','new'),show='headings',height=2)
        for col,title in (('old','原电脑代码路径'),('new','这台电脑代码路径')):self.mapping_tree.heading(col,text=title);self.mapping_tree.column(col,width=390)
        self.mapping_tree.pack(fill='x',pady=4)
        self.button(self.mapping_box,'删除选中映射',self.remove_mapping).pack(anchor='w')
        self.note(self.mapping_box,'例如：旧路径 E:\\work_code，新路径 D:\\work_code。代码文件需另行复制；工具、ZIP 和恢复目录不填在这里。')
        box=self.step(parent,'⑥ 预览并恢复','先预览确认可以恢复，再生成新副本。修改来源、账号、目标目录或映射后，需要重新预览。')
        row=ttk.Frame(box);row.pack(fill='x')
        self.button(row,'恢复预览',self.preview).pack(side='left')
        self.restore_button=self.button(row,'恢复到新目录',self.restore);self.restore_button.pack(side='left',padx=6)
        self.restore_button.configure(state='disabled')
        auxiliary=ttk.Frame(box);auxiliary.pack(fill='x',pady=(8,2))
        ttk.Label(auxiliary,text='辅助操作：',foreground='#666666').pack(side='left')
        self.copy_button=self.button(auxiliary,'复制路径',self.copy_target,locked=False)
        self.button(auxiliary,'回退默认实例…',self.rollback_default).pack(side='right')
        self.copy_button.configure(style='Toolbutton',cursor='hand2');self.copy_button.pack(side='left')
        ttk.Label(auxiliary,text='仅复制第④步的完整路径文字；新目录可填入 Cockpit，默认模式直接正常打开客户端。',foreground='#666666',wraplength=700).pack(side='left',padx=8)
        self.note(box,'新目录模式完成后：Cockpit → 添加实例 → 使用已存在目录 → 填入恢复目录 → 选择同一个个人账号 → 关闭自动同步。')

    def latest_bundle(self):
        candidates=[]
        for name in ('backups','unpacked'):
            folder=self.paths()[name]
            if folder.is_dir():candidates.extend(folder.glob('*/manifest.json'))
        return str(max(candidates,key=lambda p:p.stat().st_mtime_ns).parent) if candidates else ''
    def protected(self):return list(dict.fromkeys([Path.home()/'.codex',*core.discover()]))
    def choose_workspace(self):
        if self.busy:return
        value=filedialog.askdirectory(title='选择长期使用的工作目录（已有文件不会自动搬动）')
        if not value:return
        try:
            root=ui.write_workspace(self.settings_path,value,self.protected())
            self.workspace.set(str(root))
            if self.restore_mode.get()=='new':self.target.set(str(ui.new_output(self.paths()['restored'],'codex')))
            self._last_zip=None;self.refresh_hints()
            self.set_friendly('已记住工作目录：'+str(root)+'\n工具升级后继续使用。旧备份和实例保留在原位置，可在“恢复”页面手动选择。')
        except (OSError,core.DataError) as e:self.show_error(str(e))
    def refresh_hints(self):
        self.backup_hint.set('新备份保存到：'+str(self.paths()['backups'])+'\n当前用于校验、打包和恢复的备份：'+(self.bundle.get() or '尚未选择'))
        self.zip_hint.set('ZIP 默认保存到：'+str(self.paths()['archives'])+'\n打包生成一个 .zip 和一个同名 .zip.sha256 文件，校验文件不是第二个压缩包。')
        self.account_path.set('账号视图文件：'+self.account.get())
        folder=self.paths()['restored']
        try:count=sum(1 for p in folder.iterdir() if p.is_dir() and (p/'qingbai-restore-report.json').is_file()) if folder.is_dir() else 0
        except OSError:count='无法读取'
        self.restore_hint.set('默认模式：先退出客户端和 Cockpit，回退副本保存在 .codex 旁；迁移后直接正常打开客户端。' if self.restore_mode.get()=='default' else f'此工作目录已有恢复副本：{count} 个。预览不创建目录；每次恢复生成独立副本，旧目录保留，不自动清理。')
    def open_folder(self,path):
        path=Path(path)
        if not path.is_dir():
            messagebox.showinfo('文件夹尚未生成','首次执行相应操作后才会创建文件夹。\n'+str(path));return
        os.startfile(str(path))
    def open_archives(self):self.open_folder(Path(self._last_zip).parent if self._last_zip else self.paths()['archives'])
    def show_manual(self):
        try:text=(BASE/'操作步骤.md').read_text('utf-8-sig')
        except OSError as e:self.show_error('找不到随包提供的操作手册：'+str(e));return
        window=tk.Toplevel(self.root);window.title('详细操作手册');window.geometry('900x700')
        area=tk.Text(window,wrap='word',font=('Microsoft YaHei UI',11),padx=15,pady=10);area.pack(side='left',fill='both',expand=True)
        bar=ttk.Scrollbar(window,command=area.yview);bar.pack(side='right',fill='y');area.configure(yscrollcommand=bar.set)
        area.insert('end',text);area.configure(state='disabled')
    def set_friendly(self,text):
        self.friendly.configure(state='normal');self.friendly.delete('1.0','end');self.friendly.insert('end',text);self.friendly.configure(state='disabled')
        self.results.select(0)
    def append(self,text):
        self.log.configure(state='normal');self.log.insert('end',text);self.log.see('end');self.log.configure(state='disabled')
    def show_error(self,message):
        self.status.set('操作已停止。');self.set_friendly(message+'\n原始详情中可查看排查信息。')
        messagebox.showerror('操作已停止',message)

    def refresh_sources(self):
        if self.busy:return
        try:choices=ui.source_choices()
        except (OSError,ValueError,core.DataError) as e:self.show_error('实例配置读取失败：'+str(e));return
        previous={v['path']:v['selected'] for v in self._sources.values()}
        self.sources_tree.delete(*self.sources_tree.get_children());self._sources={}
        for item in choices:self.insert_source(item,previous.get(item['path'],True))
        self.refresh_accounts(choices)
        if not choices:self.set_friendly('未发现包含 state_5.sqlite 的 Codex 数据目录。请正常打开 Codex 后退出，或手动添加实例数据目录。')
    def insert_source(self,item,selected=True):
        iid=self.sources_tree.insert('','end',values=('☑' if selected else '☐',item['name'],item['path'],'—','—','—'))
        self._sources[iid]={**item,'selected':selected}
    def add_source(self):
        if self.busy:return
        value=filedialog.askdirectory(title='选择包含 state_5.sqlite 的实例数据目录')
        if not value:return
        path=Path(value).resolve()
        if not (path/core.STATE).is_file():self.show_error('所选目录中没有 state_5.sqlite，请选择实例的数据目录。');return
        for item in self._sources.values():
            if Path(item['path'])==path:return
        self.insert_source({'name':'手动添加的实例','path':str(path)})
    def select_sources(self,selected):
        if self.busy:return
        for iid,item in self._sources.items():
            item['selected']=selected;self.sources_tree.set(iid,'selected','☑' if selected else '☐')
    def toggle_source(self,event):
        if self.busy:return 'break'
        iid=self.sources_tree.identify_row(event.y)
        if iid and self.sources_tree.identify_column(event.x)=='#1':self.toggle_iid(iid)
    def toggle_source_key(self,event):
        if not self.busy:
            for iid in self.sources_tree.selection():self.toggle_iid(iid)
        return 'break'
    def toggle_iid(self,iid):
        item=self._sources[iid];item['selected']=not item['selected'];self.sources_tree.set(iid,'selected','☑' if item['selected'] else '☐')
    def sources(self):
        values=[Path(v['path']) for v in self._sources.values() if v['selected']]
        if not values:raise core.DataError('请至少勾选一个需要备份的数据来源。')
        return values
    def scan_finished(self,result):
        by_path={str(Path(x['home']).resolve()):x for x in result}
        for iid,item in self._sources.items():
            stats=by_path.get(str(Path(item['path']).resolve()))
            if stats:
                for col,key in (('projects','projects'),('chats','main_chats'),('archived','main_archived')):self.sources_tree.set(iid,col,stats[key])

    def refresh_accounts(self,choices=None):
        if self.busy:return
        if choices is None:
            try:choices=ui.source_choices()
            except (OSError,ValueError,core.DataError) as e:self.show_error('实例列表读取失败：'+str(e));return
        current=self.account.get();self._accounts=[{'name':'默认实例','path':str(Path.home()/'.codex')}]
        for item in choices:
            if Path(item['path'])!=Path(self._accounts[0]['path']):self._accounts.append(item)
        labels=[x['name']+' | '+x['path'] for x in self._accounts]
        self.account_combo.configure(values=labels)
        index=next((i for i,item in enumerate(self._accounts) if Path(item['path'])/core.GLOBAL==Path(current)),None)
        if index is not None:self.account_combo.current(index)
        else:self.account_choice.set('手动选择的账号视图文件')
    def account_selected(self,event=None):
        index=self.account_combo.current()
        if 0<=index<len(self._accounts):self.account.set(str(Path(self._accounts[index]['path'])/core.GLOBAL))
        self.refresh_hints()
    def toggle_advanced(self):
        if self.advanced.get():self.advanced_row.pack_forget();self.advanced.set(False)
        else:self.advanced_row.pack(fill='x');self.advanced.set(True)
    def choose_account(self):
        if self.restore_mode.get()=='default':messagebox.showinfo('默认实例账号','此模式固定读取默认 .codex 的当前账号视图，保留该电脑的登录。请先正常登录目标个人账号后退出客户端。');return
        value=filedialog.askopenfilename(title='选择目标电脑当前账号的 .codex-global-state.json',filetypes=[('JSON 文件','*.json'),('全部','*')])
        if value:self.account.set(value);self.account_choice.set('手动选择的账号视图文件');self.refresh_hints()
    def choose_target(self):
        if self.restore_mode.get()=='default':messagebox.showinfo('固定默认目录','默认实例模式固定使用：'+str(default_core.default_home()));return
        value=filedialog.asksaveasfilename(title='输入尚不存在的新目录名，不要提前创建',initialdir=str(self.paths()['restored']),initialfile='codex-restore')
        if value:self.target.set(value)
    def rollback_default(self):
        if self.busy:return
        journal=filedialog.askopenfilename(title='选择默认实例迁移的事务记录',initialdir=str(default_core.default_home().parent),filetypes=[('事务记录','*.qingbai-transaction-*'),('全部','*')])
        if journal and messagebox.askyesno('确认回退默认实例','请先退出客户端和 Cockpit。将完整另存现有默认目录（包括迁移后新增的聊天），然后还原旧默认目录；新增内容不会合并回旧目录，但会在另存目录保留。继续吗？'):
            self.invalidate_preview();self.task('回退默认实例',lambda:default_core.rollback(journal,preserve_changes=True))
    def copy_target(self):self.root.clipboard_clear();self.root.clipboard_append(self.target.get());self.status.set('已复制所选恢复目录的路径文字；未复制文件。')
    def choose_bundle(self):
        value=filedialog.askdirectory(title='选择包含 manifest.json 的备份目录')
        if value:self.use_bundle({'bundle':value})
    def bundle_changed(self):
        self.invalidate_preview();self.refresh_hints()
        if hasattr(self,'profile_choice'):self.refresh_profiles()
    def refresh_profiles(self):
        value=self.bundle.get().strip();bundle=str(Path(value).resolve()) if value else ''
        old_index=self.profile_choice.current()
        previous=self._profile_ids[old_index] if bundle==self._profiles_bundle and 0<=old_index<len(self._profile_ids) else None
        self._profiles_bundle=bundle;self._profiles=[];error=''
        if bundle:
            try:self._profiles=ui.backup_manifest(bundle).get('profiles',[])
            except (OSError,ValueError,core.DataError) as e:error=str(e)
        self._profiles=[p for p in self._profiles if isinstance(p,dict) and isinstance(p.get('id'),str)]
        self._profile_ids=[p['id'] for p in self._profiles]
        labels=[str(i+1)+' · '+Path(p.get('source_home','')).name+' | '+p.get('source_home','') for i,p in enumerate(self._profiles)]
        self.profile_choice.configure(values=labels);self.profile.set('')
        if len(labels)==1:
            self.profile_choice.pack_forget();self.profile_single.set('本备份包含 1 个来源：'+self._profiles[0].get('source_home',''))
            self.profile_label.pack(anchor='w',before=self.profile_stats);self.profile_choice.current(0)
        elif labels:
            self.profile_label.pack_forget();self.profile_choice.pack(fill='x',before=self.profile_stats)
            if previous in self._profile_ids:self.profile_choice.current(self._profile_ids.index(previous))
        else:
            self.profile_choice.pack_forget();self.profile_label.pack(anchor='w',before=self.profile_stats);self.profile_single.set(error or '请先选择一份完整备份。')
        self.update_profile_hint()
        self.profile_choice.bind('<<ComboboxSelected>>',lambda e:self.update_profile_hint())
    def update_profile_hint(self):
        i=self.profile_choice.current()
        if 0<=i<len(self._profiles):
            s=self._profiles[i].get('scan',{})
            self.profile_hint.set(f"备份记录：项目 {s.get('projects','—')} 个，主要聊天 {s.get('main_chats','—')} 条（其中归档 {s.get('main_archived','—')} 条）。")
        else:self.profile_hint.set('请选择本次要恢复的来源；当前电脑新发现的实例不会自动加入这份旧备份。' if self._profiles else '')
    def use_bundle(self,result):self.bundle.set(result['bundle'])
    def select_profile(self,profile_id):
        if profile_id not in self._profile_ids:raise core.DataError('未找到指定恢复来源：'+profile_id)
        self.profile_choice.current(self._profile_ids.index(profile_id));self.update_profile_hint();self.invalidate_preview()
    def show_mapping(self):
        if self.mapping_enabled.get():self.mapping_box.pack(fill='x',pady=4)
        else:self.mapping_box.pack_forget()
        self.invalidate_preview()
    def add_mapping(self):
        old=self.old_path.get().strip();new=self.new_path.get().strip()
        if not Path(old).is_absolute() or not Path(new).is_absolute():self.show_error('新旧代码路径都必须是完整路径，例如 E:\\work_code。');return
        if any(o.casefold()==old.casefold() for o,n in self._mapping_rows):self.show_error('这个旧路径已经添加，请先删除原映射再修改。');return
        self._mapping_rows.append((old,new));self.mapping_tree.insert('','end',values=(old,new));self.old_path.set('');self.new_path.set('');self.invalidate_preview()
    def remove_mapping(self):
        for iid in self.mapping_tree.selection():self.mapping_tree.delete(iid)
        self._mapping_rows=[tuple(self.mapping_tree.item(iid,'values')) for iid in self.mapping_tree.get_children()];self.invalidate_preview()
    def mapping(self):
        if not self.mapping_enabled.get():return []
        if self.old_path.get().strip() or self.new_path.get().strip():raise core.DataError('路径映射还有未添加的一行，请点击“添加”或清空输入框。')
        if not self._mapping_rows:raise core.DataError('已选择代码位置改变，请至少添加一组映射，或取消勾选。')
        return list(self._mapping_rows)
    def options(self):
        if not self.bundle.get().strip():raise core.DataError('请先选择备份目录或解开数据 ZIP。')
        if not self.target.get().strip() or not Path(self.target.get()).is_absolute():raise core.DataError('恢复目录必须是完整的新路径。')
        if not self.account.get().strip():raise core.DataError('请选择目标电脑正常登录后生成的账号视图文件。')
        if self.restore_mode.get()=='default' and (Path(self.target.get()).resolve()!=default_core.default_home().resolve() or Path(self.account.get()).resolve()!=(default_core.default_home()/core.GLOBAL).resolve()):raise core.DataError('默认实例模式的目录和账号视图必须来自该电脑默认 .codex，请重新选择恢复方式。')
        ui.backup_manifest(self.bundle.get())
        index=self.profile_choice.current()
        if len(self._profile_ids)>1 and index<0:raise core.DataError('这份备份有多个数据目录，请先选择本次要恢复的实例。')
        if not self._profile_ids:raise core.DataError('所选备份没有可恢复的来源。')
        return (self.bundle.get(),self.target.get(),self._profile_ids[index if index>=0 else 0],self.account.get(),self.mapping())
    def signature(self,args):
        signature=tuple(str(Path(x).resolve()) if i in (0,1,3) else (tuple(x) if i==4 else x) for i,x in enumerate(args))
        # Detect on-disk account/view changes without ever opening auth/token files.
        stamps=[]
        for path in (Path(args[0])/'manifest.json',Path(args[3])):
            try:
                stat=path.stat();stamps.append((stat.st_size,stat.st_mtime_ns))
            except OSError:stamps.append(None)
        return signature+tuple(stamps)+(self.restore_mode.get(),)
    def invalidate_preview(self):
        self._last_preview=None;self._default_marker=None
        if hasattr(self,'restore_button'):self.restore_button.configure(state='disabled')
    def preview_finished(self,result,signature=None):
        self._last_preview=signature if result.get('can_restore') else None
        self._default_marker=result.get('default_preview_marker')
        if result.get('default_blockers'):self.status.set('；'.join(result['default_blockers']))
        elif result.get('unresolved_sidebar_conflicts'):self.status.set('侧栏分组归属仍有歧义，暂不能恢复，请查看操作结果。')
        elif result.get('sidebar_account_ready') is False:self.status.set(result.get('sidebar_message','侧栏账号标记尚未识别。'))
        elif result.get('unresolved_assignment_conflicts'):self.status.set('项目归属仍有歧义，暂不能恢复，请查看操作结果。')
        elif result.get('running_clients'):self.status.set('请先完全退出客户端和 Cockpit，再重新预览默认实例迁移。')
        elif not result.get('can_restore'):self.status.set('暂不能恢复：'+result.get('account_state',{}).get('message','请查看操作结果。'))
        else:self.status.set('预览通过。请核对操作结果，再执行所选恢复方式。')
        self.sync_restore_button()
    def sync_restore_button(self):
        allowed=False
        if not self.busy and self._last_preview is not None:
            try:allowed=self.signature(self.options())==self._last_preview
            except (OSError,ValueError,core.DataError):pass
        self.restore_button.configure(state='normal' if allowed else 'disabled')

    def task(self,label,fn,on_done=None):
        if self.busy:return
        self.busy=True;self._input_states=[]
        for button in self.buttons:button.configure(state='disabled')
        for widget in self.inputs:
            self._input_states.append((widget,tuple(widget.state())))
            widget.state(['disabled'])
        self.progress.start(12);self.status.set(label+'，请稍候…')
        self.set_friendly(label+'正在进行。请等待完成，不要关闭工具。')
        self.append('\n—— '+label+' ——\n')
        def work():
            try:
                with contextlib.redirect_stdout(QueueWriter(self.events)):result=fn()
                self.events.put(('done',(label,result,on_done)))
            except Exception as error:self.events.put(('error',(ui.friendly_error(error),traceback.format_exc())))
        threading.Thread(target=work,daemon=True).start()
    def finish_busy(self):
        self.busy=False;self.progress.stop()
        for button in self.buttons:button.configure(state='normal')
        for widget,states in self._input_states:
            widget.state(['!disabled'])
            if states:widget.state(states)
        self.sync_restore_button()
    def drain(self):
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='log':self.append(value)
                elif kind=='done':
                    label,result,callback=value;self.finish_busy();self.status.set(label+'完成。')
                    self.append(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
                    self.set_friendly(ui.friendly_result(label,result))
                    try:
                        if callback:callback(result)
                    except Exception as e:self.append(traceback.format_exc());self.show_error('数据操作已完成，但界面结果更新失败：'+str(e)+'\n请查看原始详情，不要重复执行操作。')
                else:
                    message,detail=value;self.finish_busy();self.append(detail+'\n');self.show_error(message+'\n请查看操作结果与事务记录；保留备份及未完成副本，不要连续重复执行。')
        except queue.Empty:pass
        self._after=self.root.after(100,self.drain)
    def close(self):
        if self.busy:
            messagebox.showinfo('操作进行中','请等待当前操作完成后再关闭工具。中途退出可能留下未完成副本。');return
        self.root.destroy()
    def on_destroy(self,event):
        if event.widget is self.root and self._after:
            try:self.root.after_cancel(self._after)
            except tk.TclError:pass
            self._after=None
    def scan(self):
        if self.busy:return
        try:homes=self.sources()
        except core.DataError as e:self.show_error(str(e));return
        self.task('盘点',lambda:[core.scan(h) for h in homes],self.scan_finished)
    def export(self):
        if self.busy:return
        try:
            homes=self.sources();out=ui.new_output(self.paths()['backups'],'backup')
            ui.ensure_output_location(out,[*self.protected(),*homes])
        except (OSError,ValueError,core.DataError) as e:self.show_error(str(e));return
        self.task('导出并校验',lambda:core.export(homes,out),self.use_bundle)
    def verify(self):
        if self.busy:return
        bundle=self.bundle.get()
        if not bundle:self.show_error('请先导出或选择一份备份。');return
        self.task('深度校验',lambda:{'checksums':core.verify(bundle),'history':core.deep_verify(bundle)})
    def pack(self,force=False):
        if self.busy:return
        bundle=self.bundle.get()
        if not bundle:self.show_error('请先导出或选择一份备份。');return
        if force and not messagebox.askyesno('另打包一份','将生成额外 ZIP，占用更多磁盘空间。已有 ZIP 会保留。继续吗？'):return
        try:protected=self.protected();archives=self.paths()['archives']
        except (OSError,ValueError,core.DataError) as e:self.show_error('无法核对输出位置：'+str(e));return
        self.task('打包并校验',lambda:ui.pack_backup(bundle,archives,protected,force),self.pack_finished)
    def pack_finished(self,result):self._last_zip=result['zip'];self.zip_hint.set('本次 ZIP：'+result['zip']+'\n校验文件：'+result['zip']+'.sha256')
    def preview(self):
        if self.busy:return
        try:args=self.options();signature=self.signature(args)
        except (OSError,ValueError,core.DataError) as e:self.show_error(str(e));return
        is_default=self.restore_mode.get()=='default'
        self.invalidate_preview();self.task('恢复预览',lambda:default_core.preview(args[0],args[2],args[4]) if is_default else core.restore_preview(*args)[0],lambda r:self.preview_finished(r,signature))
    def restore(self):
        if self.busy:return
        try:
            args=self.options()
            if self.signature(args)!=self._last_preview:raise core.DataError('恢复设置尚未通过预览，请先点击“恢复预览”。')
        except (OSError,ValueError,core.DataError) as e:self.show_error(str(e));return
        is_default=self.restore_mode.get()=='default';marker=self._default_marker
        if is_default and not messagebox.askyesno('确认迁入默认实例','将以所选备份替换默认实例的记录，不自动合并。原默认目录完整保留为回退副本，当前登录、配置和技能保留。请确认默认实例登录的是目标个人账号，并已退出客户端及 Cockpit。继续吗？'):return
        self.invalidate_preview()
        if is_default:self.task('迁入默认实例',lambda:default_core.apply(args[0],args[2],args[4],True,marker),lambda r:self.refresh_hints())
        else:self.task('恢复到新目录',lambda:core.restore(*args),lambda r:self.refresh_hints())
    def unpack(self):
        if self.busy:return
        archive=filedialog.askopenfilename(title='选择数据备份 ZIP（不要选择工具便携包）',filetypes=[('ZIP 备份','*.zip')])
        if not archive:return
        try:
            out=ui.new_output(self.paths()['unpacked'],'backup');ui.ensure_output_location(out,self.protected())
        except (OSError,ValueError,core.DataError) as e:self.show_error(str(e));return
        self.task('解包并校验',lambda:core.unpack(archive,out),self.use_bundle)


if __name__=='__main__':
    root=tk.Tk();App(root);root.mainloop()
