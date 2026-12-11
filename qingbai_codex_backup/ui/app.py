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
from qingbai_codex_backup.system.fs_paths import Path
from qingbai_codex_backup.core import archive as core
from qingbai_codex_backup.ui import support as ui
from qingbai_codex_backup.ui import icon as app_icon
from qingbai_codex_backup.core import default_restore as default_core
from qingbai_codex_backup.system import diagnostics as diag
from qingbai_codex_backup.system import app_time
from qingbai_codex_backup.core import local_repair as repair_core
from qingbai_codex_backup.system import process_control
BASE=Path(__file__).resolve().parents[2]


class QueueWriter(io.TextIOBase):
    def __init__(self,q):self.q=q
    def write(self,text):
        self.q.put(('log',text))
        return len(text)
    def flush(self):pass


class App:
    def __init__(self,root,settings_path=None,workspace_dir=None,auto_discover=True):
        self.root=root;self.events=queue.Queue();self.buttons=[];self.inputs=[]
        self.busy=False;self._last_preview=None;self._after=None;self._repair_plan=None
        self._profile_ids=[];self._profiles_bundle=None;self._profiles=[]
        self._sources={};self._accounts=[];self._mapping_rows=[];self._last_zip=None;self._backup_origins={}
        self.settings_path=Path(settings_path) if settings_path is not None else ui.settings_file()
        warning=''
        try:app_time.read_setting(self.settings_path)
        except (OSError,ValueError) as e:warning='时区设置无法读取，暂用 UTC+08:00。原设置已保留。 '+str(e)
        self.diagnostic_log=diag.configure(self.settings_path.parent/'logs',core.VERSION)
        if auto_discover:diag.runtime_context()
        try:work=Path(workspace_dir) if workspace_dir is not None else ui.read_workspace(self.settings_path)
        except core.DataError as e:work=ui.default_workspace();warning=str(e)
        self.restore_mode=tk.StringVar(value='new')
        self._new_target=None;self._new_account=None;self._default_marker=None
        self.workspace=tk.StringVar(value=str(work.resolve()))
        self.bundle=tk.StringVar(value=self.latest_bundle())
        self.target=tk.StringVar(value=str(ui.new_output(self.paths()['restored'],'codex')))
        self.account=tk.StringVar(value=str(Path(os.environ.get('CODEX_HOME',Path.home()/'.codex'))/core.GLOBAL))
        self.account_choice=tk.StringVar();self.profile=tk.StringVar()
        self.mapping_enabled=tk.BooleanVar(value=False);self.old_path=tk.StringVar();self.new_path=tk.StringVar()
        self.status=tk.StringVar(value='就绪。先选择工作目录，再进入备份或恢复。')
        self.zip_hint=tk.StringVar();self.backup_hint=tk.StringVar();self.profile_hint=tk.StringVar();self.restore_hint=tk.StringVar()
        self.profile_single=tk.StringVar(value='请先选择一份完整备份。')
        self.backup_archive=tk.StringVar(value='未记录（当前直接使用备份数据目录）')
        self.backup_directory_label=tk.StringVar(value='备份数据目录')
        self.restore_target_hint=tk.StringVar()
        self.account_path=tk.StringVar();self.advanced=tk.BooleanVar(value=False)
        self.restore_settings_visible=tk.BooleanVar(value=False)
        app_icon.install(root,BASE)
        root.title('清柏 · Codex 本地记录备份');root.geometry('1120x900');root.minsize(960,720)
        self.frame=ttk.Frame(root,padding=14);self.frame.pack(fill='both',expand=True)
        header=ttk.Frame(self.frame);header.pack(fill='x')
        ttk.Label(header,text='Codex 本地记录备份与恢复',font=('Microsoft YaHei UI',17,'bold')).pack(side='left')
        ttk.Label(header,text='  '+core.VERSION).pack(side='left')
        more=ttk.Menubutton(header,text='更多操作');more.pack(side='right')
        self.button(header,'退出客户端和 Cockpit',self.exit_clients).pack(side='right',padx=8)
        self.more_menu=tk.Menu(more,tearoff=False);more.configure(menu=self.more_menu)
        for text,fn in [('备份与清理说明',self.show_cleanup),('显示时区…',self.choose_timezone),('打开日志文件夹',self.open_logs),('查看详细结果',self.show_details),('详细操作手册',self.show_manual),('选择已解包的备份目录',self.choose_bundle),('仅检查恢复条件',self.preview),('重新校验备份',self.verify),('额外生成一份 ZIP',lambda:self.pack(force=True)),('回退默认实例…',self.rollback_default)]:self.more_menu.add_command(label=text,command=fn)
        ttk.Label(self.frame,text='本地备份与恢复；可选新目录演练或离线迁入默认实例，原默认数据保留回退副本。').pack(anchor='w',pady=(4,8))
        workbox=ttk.LabelFrame(self.frame,text='工作目录 · 升级工具后继续使用',padding=8);workbox.pack(fill='x')
        self.entry(workbox,self.workspace,readonly=True).pack(side='left',fill='x',expand=True)
        self.button(workbox,'更改…',self.choose_workspace).pack(side='left',padx=5)
        self.button(workbox,'打开文件夹',lambda:self.open_folder(self.workspace.get()),locked=False).pack(side='left')
        self.button(workbox,'备份与清理说明',self.show_cleanup).pack(side='left',padx=(5,0))
        self.pages=ttk.Notebook(self.frame);self.pages.pack(fill='both',expand=True,pady=8)
        backup=self.page('备份');restore=self.page('恢复')
        self.build_backup(backup);self.build_restore(restore)
        repair=self.page('修正');self.build_repair(repair);self.pages.select(2)
        resultbar=ttk.Frame(self.frame);resultbar.pack(fill='x')
        ttk.Label(resultbar,textvariable=self.status,wraplength=1000).pack(side='left',fill='x',expand=True)
        self.progress=ttk.Progressbar(resultbar,mode='indeterminate',length=130);self.progress.pack(side='right')
        self.results=ttk.Notebook(self.frame);self.results.pack(fill='both',pady=(6,0))
        self.friendly=self.result_text('操作结果',9);self.log=self.result_text('原始详情',9)
        self.results.hide(1)
        self.bundle.trace_add('write',lambda *_:self.bundle_changed())
        self.target.trace_add('write',lambda *_:self.refresh_hints())
        for v in (self.target,self.account,self.profile,self.mapping_enabled,self.old_path,self.new_path,self.restore_mode):v.trace_add('write',lambda *_:self.invalidate_preview())
        self.account.trace_add('write',lambda *_:self.refresh_hints())
        self.refresh_profiles();self.refresh_hints()
        if auto_discover:self.refresh_sources()
        if warning:self.set_friendly(warning)
        else:self.set_friendly('备份：选择来源后点击“备份并生成 ZIP”，自动盘点、导出、校验和打包。\n恢复：选择备份和恢复方式，点击恢复即可自动检查；替换默认实例前会再次确认。\n详细日志已自动保存，可从“更多操作”打开。')
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.report_callback_exception=self.callback_error
        self._after=root.after(100,self.drain)
        root.bind('<Destroy>',self.on_destroy,add='+')

    def mode_changed(self):
        if self.restore_mode.get()=='default':
            if Path(self.target.get()).resolve()!=default_core.default_home().resolve():
                self._new_target=self.target.get();self._new_account=self.account.get()
            self.target.set(str(default_core.default_home()));self.account.set(str(default_core.default_home()/core.GLOBAL))
            self.target_editor.configure(state='readonly');self.account_combo.state(['disabled']);self.restore_button.configure(text='检查并迁入默认实例')
            self.account_choice.set('默认实例（保留本机当前登录）')
        else:
            if self._new_target:self.target.set(self._new_target)
            if self._new_account:self.account.set(self._new_account)
            self.target_editor.configure(state='normal');self.account_combo.state(['!disabled']);self.refresh_accounts();self.restore_button.configure(text='检查并恢复到新目录')
        self.toggle_restore_settings();self.invalidate_preview();self.refresh_hints()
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

    def exit_clients(self):
        if self.busy:return
        self._repair_plan=None;self.sync_repair_button();self.invalidate_preview()
        self.task('请求正常退出客户端',process_control.request_exit,self.exit_clients_finished)
    def exit_clients_finished(self,result,offer_force=True):
        remaining=result.get('remaining',[])
        if result.get('status')=='clients-closed':
            self.status.set('客户端已退出。请重新备份并检查后再修正。');return
        self.status.set('仍有进程未退出，暂不能修正。权限不足的进程请手动处理。')
        if not offer_force or not remaining:return
        lines=[f"{r['name']}（PID {r['pid']}）" for r in remaining]
        message='以下进程仍在运行：\n'+'\n'.join(lines)+'\n\n强制结束可能丢失未保存的工作或中断任务。浏览器连接辅助进程不在处理范围内。\n是否强制结束以上进程？'
        if not messagebox.askyesno('确认强制结束客户端',message,icon='warning',default='no',parent=self.root):
            self.status.set('已取消强制结束，未执行强杀。请手动退出剩余客户端。');return
        self.task('强制结束已确认的进程',lambda:process_control.force_exit(remaining,confirm=True),lambda value:self.exit_clients_finished(value,offer_force=False))

    def build_repair(self,parent):
        box=self.step(parent,'修正默认实例的聊天显示','仅处理默认目录里已有的各账号记录。聊天正文、历史、登录和模型设置保持不变；不合并其他目录。')
        self.note(box,'来源与修正位置：'+str(default_core.default_home()))
        self.note(box,'先保存工作，可使用右上角“退出客户端和 Cockpit”。强制结束会单独确认；浏览器辅助进程无需结束。')
        box=self.step(parent,'① 备份并检查','自动导出默认目录并生成 ZIP，检查数据结构、历史完整性和项目关联。此步骤不替换原目录。')
        self.button(box,'备份并检查修正',self.prepare_repair).pack(anchor='w')
        box=self.step(parent,'② 确认修正','检查通过后，保留整个旧默认目录，再把校验通过的修正结果放回默认路径。原目录及事务记录均保留，支持回退。')
        self.repair_button=self.button(box,'确认修正默认实例',self.apply_repair);self.repair_button.pack(anchor='w')
        self.repair_button.configure(state='disabled')
        self.note(box,'完成后从开始菜单正常打开客户端。需要撤销时，退出客户端并使用“更多操作 → 回退默认实例…”。')
    def sync_repair_button(self):
        if hasattr(self,'repair_button'):
            self.repair_button.configure(state='normal' if not self.busy and self._repair_plan and self._repair_plan.get('can_restore') else 'disabled')
    def prepare_repair(self):
        if self.busy:return
        self._repair_plan=None;self.sync_repair_button()
        try:
            out=ui.new_output(self.paths()['backups'],'repair');archives=self.paths()['archives']
            ui.ensure_output_location(out,self.protected())
        except (OSError,ValueError,core.DataError) as error:self.show_error(str(error));return
        def done(result):
            self.use_bundle(result);self.pack_finished(result)
            self._repair_plan=result if result.get('can_restore') else None;self.sync_repair_button()
            if not self._repair_plan:self.status.set('备份已保留，修正条件未通过；请查看操作结果。')
        self.task('备份并检查修正',lambda:repair_core.prepare(out,archives),done)
    def apply_repair(self):
        if self.busy:return
        plan=self._repair_plan
        if not plan or not plan.get('can_restore'):
            self.show_error('请先完成“备份并检查修正”。');return
        stats=plan.get('conversation_statistics',{})
        message='修正位置：'+plan['target']+f"\n项目 {stats.get('projects',0)} 个；主要聊天 {stats.get('main_chats',0)} 条（归档 {stats.get('main_archived',0)} 条）。"+'\n备份 ZIP：'+plan['zip']+'\n\n只修正本目录中的显示关联，不合并其他目录。聊天正文、历史、登录和模型设置保持不变。完整旧目录会保留，可回退。\n确认目标个人账号已登录且客户端和 Cockpit 已完全退出，继续修正吗？'
        if not messagebox.askyesno('确认修正默认实例',message):return
        self._repair_plan=None;self.sync_repair_button()
        self.task('修正默认实例',lambda:repair_core.apply(plan,confirm=True),lambda result:self.refresh_hints())

    def build_backup(self,parent):
        box=self.step(parent,'选择备份来源','自动发现本机实例；可取消不需要的来源。同一目录只备份一次。')
        row=ttk.Frame(box);row.pack(fill='x')
        self.button(row,'刷新来源',self.refresh_sources).pack(side='left',padx=(0,6))
        self.button(row,'添加其他目录',self.add_source).pack(side='left')
        cols=('selected','name','path','projects','chats','archived')
        self.sources_tree=ttk.Treeview(box,columns=cols,show='headings',height=5,selectmode='browse')
        for name,title,width in zip(cols,('备份','实例','数据目录','项目','主要聊天','其中归档'),(45,110,460,65,75,75)):
            self.sources_tree.heading(name,text=title);self.sources_tree.column(name,width=width,minwidth=40,stretch=name=='path')
        self.sources_tree.pack(fill='x',pady=5);self.sources_tree.bind('<Button-1>',self.toggle_source)
        self.sources_tree.bind('<space>',self.toggle_source_key)
        self.note(box,'备份本地项目登记、聊天和附件；项目代码及未下载的云端记录不在备份范围内。')
        box=self.step(parent,'开始备份','保存工作后退出需要备份的实例。盘点、导出、完整校验和 ZIP 打包会自动完成。')
        row=ttk.Frame(box);row.pack(fill='x')
        self.button(row,'备份并生成 ZIP',self.backup).pack(side='left')
        self.button(row,'打开备份文件夹',self.open_archives,locked=False).pack(side='left',padx=8)
        ttk.Label(box,textvariable=self.backup_hint,wraplength=890).pack(anchor='w',pady=4)
        ttk.Label(box,textvariable=self.zip_hint,wraplength=890).pack(anchor='w',pady=4)

    def build_restore(self,parent):
        box=self.step(parent,'选择备份','选择 ZIP 后自动解包并校验；已解包的备份可从“更多操作”选择。')
        row=ttk.Frame(box);row.pack(fill='x')
        ttk.Label(row,text='备份 ZIP',width=16).pack(side='left')
        self.entry(row,self.backup_archive,readonly=True).pack(side='left',fill='x',expand=True)
        self.button(row,'选择备份 ZIP',self.unpack).pack(side='left',padx=(6,0))
        row=ttk.Frame(box);row.pack(fill='x',pady=(4,0))
        ttk.Label(row,textvariable=self.backup_directory_label,width=16).pack(side='left')
        self.entry(row,self.bundle,readonly=True).pack(side='left',fill='x',expand=True)
        self.profile_label=ttk.Label(box,textvariable=self.profile_single,wraplength=890);self.profile_label.pack(anchor='w',pady=(6,0))
        self.profile_choice=ttk.Combobox(box,textvariable=self.profile,state='readonly');self.inputs.append(self.profile_choice)
        self.profile_stats=ttk.Label(box,textvariable=self.profile_hint,wraplength=890);self.profile_stats.pack(anchor='w',pady=3)
        box=self.step(parent,'选择恢复方式')
        for title,value in [('恢复到新目录（保留当前实例）','new'),('迁入默认实例（退出客户端后操作，保留回退副本）','default')]:
            control=ttk.Radiobutton(box,text=title,value=value,variable=self.restore_mode,command=self.mode_changed)
            control.pack(anchor='w');self.inputs.append(control)
        ttk.Label(box,textvariable=self.restore_target_hint,wraplength=890).pack(anchor='w',pady=(4,0))
        ttk.Label(box,textvariable=self.restore_hint,wraplength=890,foreground='#555555').pack(anchor='w',pady=4)
        toggle=ttk.Checkbutton(box,text='更多恢复设置（账号、目录、代码位置）',variable=self.restore_settings_visible,command=self.toggle_restore_settings)
        toggle.pack(anchor='w');self.inputs.append(toggle)
        self.restore_settings=ttk.Frame(parent)
        self.account_box=self.step(self.restore_settings,'目标账号','优先使用当前启动实例；只有一个可用账号视图时自动选择。这里不读取登录令牌。')
        row=ttk.Frame(self.account_box);row.pack(fill='x')
        self.account_combo=ttk.Combobox(row,textvariable=self.account_choice,state='readonly');self.inputs.append(self.account_combo)
        self.account_combo.pack(side='left',fill='x',expand=True);self.account_combo.bind('<<ComboboxSelected>>',self.account_selected)
        self.button(row,'重新发现',self.refresh_accounts).pack(side='left',padx=5)
        self.button(row,'选择账号视图文件',self.choose_account).pack(side='left')
        self.advanced_row=ttk.Frame(self.account_box)
        self.path_row(self.advanced_row,self.account,self.choose_account)
        ttk.Label(self.account_box,textvariable=self.account_path,wraplength=890).pack(anchor='w',pady=3)
        self.target_box=self.step(self.restore_settings,'新目录位置','自动生成尚不存在的独立目录；已有目录不会被覆盖。')
        target_row=self.path_row(self.target_box,self.target,self.choose_target)
        self.target_editor=target_row.winfo_children()[0]
        box=self.step(self.restore_settings,'项目代码位置（可选）','代码位置没变，或只查看聊天时，无需填写。此设置不搬动代码。')
        checkbox=ttk.Checkbutton(box,text='代码位置改变，需要填写旧路径和新路径',variable=self.mapping_enabled,command=self.show_mapping)
        checkbox.pack(anchor='w');self.inputs.append(checkbox)
        self.mapping_box=ttk.Frame(box)
        row=ttk.Frame(self.mapping_box);row.pack(fill='x')
        ttk.Label(row,text='旧路径').pack(side='left');self.entry(row,self.old_path).pack(side='left',fill='x',expand=True,padx=4)
        ttk.Label(row,text='新路径').pack(side='left');self.entry(row,self.new_path).pack(side='left',fill='x',expand=True,padx=4)
        self.button(row,'添加',self.add_mapping).pack(side='left')
        self.mapping_tree=ttk.Treeview(self.mapping_box,columns=('old','new'),show='headings',height=2)
        for col,title in (('old','原代码路径'),('new','新代码路径')):self.mapping_tree.heading(col,text=title);self.mapping_tree.column(col,width=390)
        self.mapping_tree.pack(fill='x',pady=4)
        self.button(self.mapping_box,'删除选中映射',self.remove_mapping).pack(anchor='w')
        self.restore_actions=self.step(parent,'开始恢复','点击后自动检查账号、备份和恢复条件；迁入默认实例会在检查通过后确认替换范围。')
        row=ttk.Frame(self.restore_actions);row.pack(fill='x')
        self.restore_button=self.button(row,'检查并恢复到新目录',self.restore);self.restore_button.pack(side='left')
        self.restore_button.configure(state='disabled')
        auxiliary=ttk.Frame(self.restore_actions);auxiliary.pack(fill='x',pady=(7,0))
        self.copy_button=self.button(auxiliary,'复制路径',self.copy_target,locked=False)
        self.copy_button.configure(style='Toolbutton',cursor='hand2');self.copy_button.pack(side='left')
        self.note(auxiliary,'仅复制恢复目录文字；恢复后的启动方式会显示在操作结果中。')

    def toggle_restore_settings(self):
        if self.restore_settings_visible.get():self.restore_settings.pack(fill='x',before=self.restore_actions)
        else:self.restore_settings.pack_forget()
        if self.restore_mode.get()=='default':
            self.account_box.pack_forget();self.target_box.pack_forget()
        else:
            self.account_box.pack(fill='x',before=self.restore_settings.winfo_children()[-1],pady=(0,7))
            self.target_box.pack(fill='x',after=self.account_box,pady=(0,7))

    def backup(self):
        if self.busy:return
        try:
            homes=self.sources();out=ui.new_output(self.paths()['backups'],'backup')
            protected=[*self.protected(),*homes];archives=self.paths()['archives']
            ui.ensure_output_location(out,protected)
        except (OSError,ValueError,core.DataError) as error:self.show_error(str(error));return
        def work():
            diag.event('backup.sources',homes=[str(h) for h in homes])
            stats=[core.scan(home) for home in homes]
            exported=core.export(homes,out)
            archive=ui.pack_backup(out,archives,protected)
            return {**exported,**archive,'source_statistics':stats}
        def done(result):
            self.use_bundle(result);self.pack_finished(result);self.scan_finished(result['source_statistics'])
        self.task('备份并生成 ZIP',work,done)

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
    def choose_timezone(self):
        if self.busy:return
        window=tk.Toplevel(self.root);window.title('显示时区');window.resizable(False,False);window.transient(self.root)
        box=ttk.Frame(window,padding=16);box.pack(fill='both',expand=True)
        ttk.Label(box,text='时间显示与新文件命名使用的时区（默认 UTC+08:00）').pack(anchor='w')
        value=tk.StringVar(value=app_time.name())
        choices=[f"UTC{'+' if n>=0 else '-'}{abs(n)//60:02}:{abs(n)%60:02}" for n in range(-720,841,15)]
        combo=ttk.Combobox(box,textvariable=value,values=choices,width=22);combo.pack(anchor='w',pady=8)
        ttk.Label(box,text='可直接输入，例如 UTC+05:30。原聊天时间和旧备份不改写。').pack(anchor='w')
        def save():
            try:
                chosen=self.set_timezone(value.get())
            except (OSError,ValueError,core.DataError) as error:
                messagebox.showerror('无法保存时区',str(error),parent=window);return
            window.destroy();self.set_friendly('已保存显示时区：'+chosen+'。之后的时间显示、日志和新目录名称按此时区生成；已有文件名称保持不变。')
        ttk.Button(box,text='保存',command=save).pack(anchor='e',pady=(12,0));combo.focus_set()
    def set_timezone(self,value):
        if self.busy:raise core.DataError('请等待当前操作完成后再修改时区。')
        chosen=ui.write_timezone(self.settings_path,value,self.protected())
        diag.event('settings.timezone_changed',timezone=chosen)
        return chosen
    def refresh_hints(self):
        origin=self.backup_context()
        self.backup_archive.set(origin['backup_archive_path'] or '未记录（当前直接使用备份数据目录）')
        self.backup_directory_label.set('解包目录（校验后）' if origin.get('backup_directory_kind')=='unpacked' else '备份数据目录')
        self.restore_target_hint.set('恢复目标：'+self.target.get())
        self.backup_hint.set('新备份保存到：'+str(self.paths()['backups'])+'\n当前用于校验、打包和恢复的备份：'+(self.bundle.get() or '尚未选择'))
        self.zip_hint.set('ZIP 默认保存到：'+str(self.paths()['archives'])+'\n打包生成一个 .zip 和一个同名 .zip.sha256 文件，校验文件不是第二个压缩包。')
        self.account_path.set('账号视图文件：'+self.account.get())
        folder=self.paths()['restored']
        try:count=sum(1 for p in folder.iterdir() if p.is_dir() and (p/'qingbai-restore-report.json').is_file()) if folder.is_dir() else 0
        except OSError:count='无法读取'
        self.restore_hint.set('默认模式：先退出客户端和 Cockpit，回退副本保存在 .codex 旁；迁移后直接正常打开客户端。' if self.restore_mode.get()=='default' else f'恢复到：{self.target.get()}\n已有恢复副本：{count} 个；新副本使用独立目录。目标账号视图：{self.account.get() or '请选择目标账号'}')
    def open_folder(self,path):
        path=Path(path)
        if not path.is_dir():
            messagebox.showinfo('文件夹尚未生成','首次执行相应操作后才会创建文件夹。\n'+str(path));return
        os.startfile(str(path))
    def open_archives(self):self.open_folder(Path(self._last_zip).parent if self._last_zip else self.paths()['archives'])
    def open_logs(self):self.open_folder(self.diagnostic_log.parent)
    def show_details(self):self.results.add(self.log.master);self.results.select(self.log.master)
    def cleanup_rows(self):
        archive=self.backup_context().get('backup_archive_path') or ''
        return ui.cleanup_inventory(self.workspace.get(),default_core.default_home(),archive,self.protected())
    def show_cleanup(self):
        if self.busy:return
        try:items=self.cleanup_rows()
        except (OSError,ValueError,core.DataError) as error:self.show_error('无法读取备份位置：'+str(error));return
        window=tk.Toplevel(self.root);window.title('备份与清理说明');window.geometry('1080x650');window.minsize(850,500)
        box=ttk.Frame(window,padding=14);box.pack(fill='both',expand=True)
        ttk.Label(box,text='先确认聊天和项目正常，再清理；本页只列位置和说明，不自动删除。',font=('Microsoft YaHei UI',11,'bold')).pack(anchor='w')
        ttk.Label(box,text='默认 .codex 不可删除。至少保留一份完整 ZIP 与校验文件；原默认回退副本和事务记录建议稳定使用后再成对处理。',wraplength=1000).pack(anchor='w',pady=7)
        frame=ttk.Frame(box);frame.pack(fill='both',expand=True)
        table=ttk.Treeview(frame,columns=('kind','path','state'),show='headings',selectmode='browse')
        for key,title,width in [('kind','文件用途',185),('path','实际位置',640),('state','状态',140)]:
            table.heading(key,text=title);table.column(key,width=width,minwidth=80,stretch=key=='path')
        scroll=ttk.Scrollbar(frame,orient='vertical',command=table.yview);table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');table.pack(fill='both',expand=True)
        horizontal=ttk.Scrollbar(box,orient='horizontal',command=table.xview);table.configure(xscrollcommand=horizontal.set);horizontal.pack(fill='x')
        advice=tk.StringVar(value='选中一行，查看保留与清理建议。')
        ttk.Label(box,textvariable=advice,wraplength=1000,justify='left').pack(anchor='w',fill='x',pady=10)
        by_id={}
        for item in items:
            iid=table.insert('','end',values=(item['kind'],item['path'],item['state']));by_id[iid]=item
        def selected():
            ids=table.selection();return by_id.get(ids[0]) if ids else None
        def changed(_=None):
            item=selected()
            if item:advice.set(item['kind']+'：'+item['path']+'\n'+item['advice'])
        def open_parent():
            item=selected()
            if item:self.open_folder(Path(item['path']).parent)
        def copy_path():
            item=selected()
            if item:self.root.clipboard_clear();self.root.clipboard_append(item['path'])
        table.bind('<<TreeviewSelect>>',changed)
        actions=ttk.Frame(box);actions.pack(fill='x')
        ttk.Button(actions,text='打开所在文件夹',command=open_parent).pack(side='left')
        ttk.Button(actions,text='复制路径',command=copy_path).pack(side='left',padx=7)
        ttk.Button(actions,text='关闭',command=window.destroy).pack(side='right')
        self._cleanup_window=window;self._cleanup_table=table;self._cleanup_advice=advice
        if by_id:
            iid=next(iter(by_id));table.selection_set(iid);changed()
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
        diag.event('ui.stopped',message=message)
        message=message+'\n详细日志：'+str(self.diagnostic_log)
        self.status.set('操作已停止，详细日志已保存。');self.set_friendly(message)
        messagebox.showerror('操作已停止',message)
    def callback_error(self,kind,value,tb):
        diag.event('ui.callback_exception',error_type=kind.__name__,message=str(value),traceback=''.join(traceback.format_exception(kind,value,tb)))
        self.show_error('界面操作未完成，请保留日志并核对最后一次操作结果。'+('后台任务仍在运行，请等待完成后再关闭。' if self.busy else ''))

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
        if self.restore_mode.get()=='new' and not core.account_view_status(current,self.bundle.get() or self.paths()['unpacked']).get('ready'):
            ready=[Path(item['path'])/core.GLOBAL for item in self._accounts if core.account_view_status(Path(item['path'])/core.GLOBAL,self.bundle.get() or self.paths()['unpacked']).get('ready')]
            if len(ready)==1:self.account.set(str(ready[0]));current=self.account.get()
            elif len(ready)>1:
                self.account.set('');current='';self.restore_settings_visible.set(True);self.toggle_restore_settings()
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
        if self.busy:return
        value=filedialog.askdirectory(title='选择包含 manifest.json 的备份目录')
        if value:
            self.bundle.set('');self.task('校验备份',lambda:ui.checked_bundle(value),self.use_bundle)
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
            self.profile_choice.pack_forget();self.profile_single.set('原始数据来源（备份时）：'+self._profiles[0].get('source_home',''))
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
    def backup_context(self,bundle=None):
        value=self.bundle.get() if bundle is None else bundle
        key=str(Path(value).resolve()) if value else ''
        return {'backup_archive_path':'','backup_data_directory':key,**self._backup_origins.get(key,{})}
    def use_bundle(self,result):
        key=str(Path(result['bundle']).resolve())
        # Bind provenance to this exact directory; never carry another ZIP forward.
        origin={'backup_archive_path':result.get('backup_archive_path') or result.get('zip',''),
                'backup_directory_kind':result.get('backup_directory_kind','directory')}
        self._backup_origins[key]=origin
        self.bundle.set(result['bundle'])
    def restore_confirmation(self,plan,args):
        locations={**plan,**self.backup_context(args[0]),'target':args[1]}
        stats=plan.get('conversation_statistics',{})
        return '\n'.join(ui.backup_location_lines(locations))+'\n备份时间：'+app_time.format_timestamp(plan.get('backup_created_at','未记录'))+f"\n备份主要聊天：{stats.get('main_chats','—')} 条；原默认目录有 {plan.get('target_only_threads',0)} 个备份未包含的会话。\n\n将以备份替换默认记录，不自动合并。原默认目录完整保留，登录、配置、技能和插件保留。确认默认实例为目标账号并已退出客户端与 Cockpit，继续吗？"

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
        if hasattr(self,'restore_button'):self.sync_restore_button()
    def preview_finished(self,result,signature=None):
        self._preview_result=result
        self._last_preview=signature if result.get('can_restore') else None
        self._default_marker=result.get('default_preview_marker')
        if result.get('default_blockers'):self.status.set('；'.join(result['default_blockers']))
        elif result.get('unresolved_sidebar_conflicts'):self.status.set('侧栏分组归属仍有歧义，暂不能恢复，请查看操作结果。')
        elif result.get('sidebar_account_ready') is False:self.status.set(result.get('sidebar_message','侧栏账号标记尚未识别。'))
        elif result.get('unresolved_assignment_conflicts'):self.status.set('项目归属仍有歧义，暂不能恢复，请查看操作结果。')
        elif result.get('running_clients'):self.status.set('请先完全退出客户端和 Cockpit，再重新预览默认实例迁移。')
        elif not result.get('can_restore'):self.status.set('暂不能恢复：'+result.get('account_state',{}).get('message','请查看操作结果。'))
        else:self.status.set('检查通过，可以恢复。')
        self.sync_restore_button()
    def sync_restore_button(self):
        allowed=False
        if not self.busy:
            try:self.options();allowed=True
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
        context={'mode':self.restore_mode.get(),'bundle':self.bundle.get(),'target':self.target.get(),'account_state_file':self.account.get(),'profile':self.profile.get(),'mapping_count':len(self._mapping_rows)}
        def work():
            try:
                with diag.operation(label,**context),contextlib.redirect_stdout(QueueWriter(self.events)):
                    result=fn();diag.event('operation.result',**diag.result_summary(result))
                self.events.put(('done',(label,result,on_done)))
            except Exception as error:self.events.put(('error',(ui.friendly_error(error),traceback.format_exc())))
        threading.Thread(target=work,daemon=True).start()
    def finish_busy(self):
        self.busy=False;self.progress.stop()
        for button in self.buttons:button.configure(state='normal')
        for widget,states in self._input_states:
            widget.state(['!disabled'])
            if states:widget.state(states)
        self.sync_restore_button();self.sync_repair_button()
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
                    except Exception as e:diag.exception('ui.callback_failed',e);self.append(traceback.format_exc());self.show_error('数据操作已完成，但界面结果更新失败：'+str(e)+'\n请保留日志，不要重复执行操作。')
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
            diag.event('session.closed')
            diag.close()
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
    def preview(self,continue_restore=False):
        if self.busy:return
        try:args=self.options();signature=self.signature(args)
        except (OSError,ValueError,core.DataError) as e:self.show_error(str(e));return
        is_default=self.restore_mode.get()=='default';context=self.backup_context(args[0])
        def preflight():
            diag.runtime_context(Path(args[3]).parent)
            result=default_core.preview(args[0],args[2],args[4]) if is_default else core.restore_preview(*args)[0]
            return {**result,**context}
        def done(result):
            self.preview_finished(result,signature)
            if continue_restore and result.get('can_restore') and self.signature(self.options())==signature:self.restore()
        self.invalidate_preview();self.task('检查恢复条件',preflight,done)
    def restore(self):
        if self.busy:return
        try:
            args=self.options()
            if self.signature(args)!=self._last_preview:
                self.preview(continue_restore=True);return
        except (OSError,ValueError,core.DataError) as e:self.show_error(str(e));return
        is_default=self.restore_mode.get()=='default';marker=self._default_marker
        if is_default:
            plan=self._preview_result
            message=self.restore_confirmation(plan,args)
            if not messagebox.askyesno('确认迁入默认实例',message):diag.event('restore.cancelled');return
        self.invalidate_preview()
        context=self.backup_context(args[0])
        if is_default:self.task('迁入默认实例',lambda:{**default_core.apply(args[0],args[2],args[4],True,marker),**context},lambda r:self.refresh_hints())
        else:self.task('恢复到新目录',lambda:{**core.restore(*args),**context},lambda r:self.refresh_hints())
    def unpack(self):
        if self.busy:return
        archive=filedialog.askopenfilename(title='选择数据备份 ZIP（不要选择工具便携包）',filetypes=[('ZIP 备份','*.zip')])
        if not archive:return
        self.bundle.set('')
        try:
            out=ui.new_output(self.paths()['unpacked'],'backup');ui.ensure_output_location(out,self.protected())
        except (OSError,ValueError,core.DataError) as e:self.show_error(str(e));return
        self.task('解包并校验',lambda:ui.open_backup(archive,out),self.use_bundle)


if __name__=='__main__':
    root=tk.Tk();App(root);root.mainloop()
