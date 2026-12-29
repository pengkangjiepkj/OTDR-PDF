"""Windows front end. Pass sys.argv[1:] to main for Explorer folder drops."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
from queue import Empty, Queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from export_engine import collect, export


INK = "#183246"
MUTED = "#486477"
TEAL = "#006D67"
BG = "#F5F8FA"
ERROR = "#AD3426"
WHITE = "#FFFFFF"
FONT = "Microsoft YaHei UI"


def work_area(root):
    if os.name == "nt":
        from ctypes.wintypes import RECT
        rect = RECT()
        if ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0):
            return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
    return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()


def available_pdf(directory, stem):
    result = directory / (stem + ".pdf")
    i = 1
    while result.exists():
        i += 1
        result = directory / f"{stem} ({i}).pdf"
    return result


class App:
    def __init__(self, root, args):
        self.root = root
        root.withdraw()
        root.title("SOR 批量导出 v2.1  ·  OTDR 测试报告")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.busy = None
        self.inbox = Queue()
        self.folders = []
        self.files = []
        self.single_source = False
        self.saved = None
        self.recursive = tk.BooleanVar(value=False)
        self.hide_page_numbers = tk.BooleanVar(value=True)
        self.metres = tk.BooleanVar(value=True)
        self.controls = []
        self.last_dir = None

        left, top, sw, sh = work_area(root)
        # Negative Tk font sizes are in pixels. Scale paddings and fonts together.
        unit = min(root.winfo_fpixels("1i") / 96, sw / 715, sh / 540)
        px = lambda n: max(1, round(n * unit))
        font = lambda n, weight="normal": (FONT, -px(n), weight)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Horizontal.TProgressbar", background=TEAL, troughcolor="#DDE8EC",
                        borderwidth=0, lightcolor=TEAL, darkcolor=TEAL, thickness=px(6))
        style.configure("TCheckbutton", background=BG, foreground=INK, font=font(14))
        style.map("TCheckbutton", background=[("active", BG)], foreground=[("disabled", MUTED)])

        def label(frame, text, color=INK, size=14, weight="normal", **kwargs):
            return tk.Label(frame, text=text, fg=color, bg=BG, font=font(size, weight),
                            anchor="w", padx=0, pady=0, **kwargs)

        def button(frame, title, action, primary=False):
            b = tk.Button(frame, text=title, command=action, relief="flat", borderwidth=0,
                          bg=TEAL if primary else "#E1EBEF", fg=WHITE if primary else INK,
                          activebackground="#005C58" if primary else "#D0E3E7",
                          activeforeground=WHITE if primary else INK,
                          disabledforeground="#ACC9C8" if primary else "#8196A4",
                          cursor="hand2", font=font(14, "bold" if primary else "normal"),
                          padx=px(15), pady=px(8), highlightthickness=0)
            b.bind("<Return>", lambda e: b.invoke())
            self.controls.append(b)
            return b

        main = tk.Frame(root, bg=BG, padx=px(24), pady=px(20))
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)
        head = tk.Frame(main, bg=BG)
        head.grid(row=0, column=0, sticky="ew")
        label(head, "SOR 批量导出  v2.1", size=23, weight="bold").pack(side="left")
        label(head, "T3Lab   /   OTDR", TEAL, 13, "bold").pack(side="right")
        label(main, "可添加多个文件夹。直接导出的合并 PDF 已带书签，无需再次核对。", MUTED).grid(
            row=1, column=0, sticky="w", pady=(px(4), px(16)))

        tools = tk.Frame(main, bg=BG)
        tools.grid(row=2, column=0, sticky="ew", pady=(0, px(8)))
        self.add = button(tools, "添加文件夹…", self.choose_folder)
        self.add.pack(side="left")
        self.remove = button(tools, "移除选中项", self.remove_selected)
        self.remove.pack(side="left", padx=px(8))
        check = ttk.Checkbutton(tools, text="包含子文件夹", variable=self.recursive,
                                command=self.scan)
        check.pack(side="right")
        self.controls.append(check)

        box = tk.Frame(main, bg=WHITE, highlightthickness=1, highlightbackground="#CEDDE4")
        box.grid(row=3, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.listbox = tk.Listbox(box, font=font(14), selectmode="extended", exportselection=False,
                                  height=4, width=1, bg=WHITE, fg=INK, highlightthickness=0,
                                  bd=0, selectbackground="#CEEDE9", selectforeground=INK,
                                  activestyle="none", disabledforeground=MUTED)
        self.listbox.grid(row=0, column=0, sticky="nsew", padx=px(8), pady=px(6))
        self.controls.append(self.listbox)
        sy = ttk.Scrollbar(box, orient="vertical", command=self.listbox.yview)
        sx = ttk.Scrollbar(box, orient="horizontal", command=self.listbox.xview)
        sy.grid(row=0, column=1, sticky="ns")
        sx.grid(row=1, column=0, sticky="ew")
        self.listbox.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
        self.empty = tk.Label(box, text="点击“添加文件夹”，或将文件夹拖到程序图标上。",
                              font=font(14), fg=MUTED, bg=WHITE, cursor="hand2")
        self.empty.bind("<Button-1>", lambda e: self.choose_folder())
        self.listbox.bind("<<ListboxSelect>>", lambda e: self.update_buttons())
        self.listbox.bind("<Delete>", lambda e: self.remove_selected())
        root.bind("<Control-o>", lambda e: self.choose_folder())

        summary = tk.Frame(main, bg=BG)
        summary.grid(row=4, column=0, sticky="ew", pady=(px(10), px(7)))
        self.count = label(summary, "", TEAL, 14, "bold")
        self.count.pack(side="left")
        self.open_button = button(summary, "打开 PDF", self.open_result)
        self.open_button.configure(pady=px(3))
        self.bar = ttk.Progressbar(main, mode="determinate", maximum=1)
        self.bar.grid(row=5, column=0, sticky="ew")
        self.status = label(main, "", MUTED, 13, width=1)
        self.status.grid(row=6, column=0, sticky="ew", pady=(px(7), px(14)))

        actions = tk.Frame(main, bg=BG)
        actions.grid(row=7, column=0, sticky="ew")
        self.verify = button(actions, "核对已有 PDF 并重建书签…", lambda: self.save(True))
        self.verify.pack(side="left")
        self.generate = button(actions, "导出合并 PDF…", lambda: self.save(False), True)
        self.generate.pack(side="right")
        options = tk.Frame(actions, bg=BG)
        options.pack(side="left", expand=True, padx=px(6))
        for text, var in (("隐藏底部页码", self.hide_page_numbers), ("长度转为米", self.metres)):
            option = ttk.Checkbutton(options, text=text, variable=var)
            option.pack(side="left", padx=px(5))
            self.controls.append(option)
        units = label(main, "", MUTED, 12)
        units.grid(row=8, column=0, sticky="w", pady=(px(9), 0))

        def explain_units(*_):
            units.configure(text="长度、量程、事件位置和区段距离均转为米，衰减系数仍用 dB/km。"
                            if self.metres.get() else "直接导出使用 km，核对已有 PDF 时保留原单位。")

        self.metres.trace_add("write", explain_units)
        explain_units()
        label(main, "直接导出使用 T3Lab 原始事件，不重新分析，结果可能与 OTDR 工具箱不同。\n"
                    "核对时只选一个直接存放 SOR 的文件夹。支持工具箱或本工具的报告，每页一条记录。",
              MUTED, 12, justify="left").grid(row=9, column=0, sticky="w")
        self.scan()
        root.update_idletasks()
        width = max(px(682), root.winfo_reqwidth() + px(10))
        height = max(px(485), root.winfo_reqheight() + px(10))
        root.minsize(width, height)
        x = left + (sw - width) // 2
        y = top + (sh - height + px(24)) // 2
        root.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")
        root.deiconify()
        self.add.focus_set()
        if args:
            root.after(80, lambda: self.add_paths(args))

    def update_buttons(self):
        active = self.busy is None
        self.remove.configure(state="normal" if active and self.listbox.curselection() else "disabled")
        ready = active and bool(self.files)
        self.generate.configure(state="normal" if ready else "disabled")
        self.verify.configure(state="normal" if ready and self.single_source else "disabled")

    def set_busy(self, operation=None):
        self.busy = operation
        for control in self.controls:
            control.configure(state="disabled" if operation else "normal")
        self.update_buttons()

    def choose_folder(self):
        if self.busy:
            return
        path = filedialog.askdirectory(parent=self.root, title="选择包含 SOR 文件的文件夹",
                                       initialdir=self.last_dir, mustexist=True)
        if path:
            self.add_paths([path])

    def add_paths(self, items):
        if self.busy:
            return
        paths = [Path(os.path.abspath(item)) for item in items]
        bad = [str(item) for item in paths if not item.is_dir()]
        if bad:
            messagebox.showerror("无法添加", "请选择可访问的文件夹。本次未添加任何项目。\n\n"
                                 + "\n".join(bad[:4]), parent=self.root)
            return
        for path in paths:
            self.last_dir = str(path.parent)
            if path not in map(Path, self.folders):
                self.folders.append(str(path))
                self.listbox.insert("end", str(path))
        self.listbox.see("end")
        self.scan()

    def remove_selected(self):
        if self.busy:
            return
        for i in reversed(self.listbox.curselection()):
            del self.folders[i]
            self.listbox.delete(i)
        self.scan()

    def scan(self):
        self.files = []
        self.single_source = False
        self.saved = None
        self.open_button.pack_forget()
        self.bar.configure(value=0, maximum=1)
        self.count.configure(text=f"{len(self.folders)} 个文件夹")
        if not self.folders:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")
            self.status.configure(text="请先添加文件夹。", fg=MUTED)
            self.update_buttons()
            return
        self.empty.place_forget()
        self.status.configure(text="正在查找 SOR 文件…", fg=MUTED)
        self.start("scan", collect, self.folders.copy(), self.recursive.get())

    def save(self, preserve):
        if self.busy or not self.files or (preserve and not self.single_source):
            return
        first = Path(self.folders[0])
        single = len(self.folders) == 1
        original = None
        if preserve:
            original = filedialog.askopenfilename(parent=self.root, initialdir=str(first),
                         title="选择 OTDR 工具箱或本工具导出的 PDF（每页一条记录）",
                         filetypes=[("PDF 报告", "*.pdf")])
            if not original:
                return
        stem = (first.name if single and first.name else "合并") + "_OTDR测试报告"
        if preserve:
            stem += "_书签版"
        folder = first if single else first.parent
        while True:
            path = filedialog.asksaveasfilename(parent=self.root, title="另存为一份 PDF",
                       initialdir=str(folder), initialfile=available_pdf(folder, stem).name,
                       defaultextension=".pdf", filetypes=[("PDF 报告", "*.pdf")],
                       confirmoverwrite=False)
            if not path:
                return
            target = Path(path)
            if target.suffix.lower() != ".pdf":
                target = Path(path + ".pdf")
            if not target.exists():
                break
            messagebox.showwarning("同名文件已存在", "为保留已有文件，请另选文件名。", parent=self.root)
            folder, stem = target.parent, target.stem
        self.saved = target
        self.open_button.pack_forget()
        self.status.configure(text="正在核对报告…" if preserve else "正在生成 PDF…", fg=MUTED)
        self.bar.configure(value=0, maximum=len(self.files))
        self.start("verify" if preserve else "export", export, self.files, str(target),
                   self.progress, original, self.hide_page_numbers.get(), self.metres.get())

    def start(self, operation, fn, *args):
        self.set_busy(operation)

        def worker():
            try:
                self.inbox.put(("done", fn(*args)))
            except Exception as exc:
                self.inbox.put(("error", str(exc) or type(exc).__name__))

        threading.Thread(target=worker, daemon=True).start()
        self.root.after(60, self.poll)

    def progress(self, done, total, detail):
        self.inbox.put(("progress", (done, total, detail)))

    def poll(self):
        recent = None
        try:
            while True:
                kind, value = self.inbox.get_nowait()
                if kind != "progress":
                    break
                recent = value
        except Empty:
            if recent:
                i, n, detail = recent
                self.bar.configure(value=i, maximum=max(1, n))
                self.status.configure(text=detail)
            self.root.after(80, self.poll)
            return
        operation = self.busy
        self.set_busy()
        if kind == "error":
            title = {"scan": "查找文件失败", "verify": "核对报告失败", "export": "导出失败"}[operation]
            self.bar.configure(value=0)
            self.status.configure(text=title + "，请检查后重试。", fg=ERROR)
            messagebox.showerror(title, value[:1500], parent=self.root)
        elif operation == "scan":
            self.files = value
            if value and len(self.folders) == 1:
                source = Path(self.folders[0]).resolve()
                self.single_source = all(p.parent == source for _, p in value)
            self.count.configure(text=f"{len(self.folders)} 个文件夹    /    {len(value):,} 个 SOR 文件")
            self.update_buttons()
            if value:
                msg = ("文件已就绪。点击“导出合并 PDF”即可生成带书签的报告。" if self.single_source
                       else "可以直接导出。核对已有 PDF 时，请只选一个直接存放 SOR 的文件夹。")
                self.status.configure(text=msg, fg=MUTED)
            else:
                msg = "未找到 SOR 文件，可勾选“包含子文件夹”再试。" if not self.recursive.get() else "未找到 SOR 文件，请检查所选文件夹。"
                self.status.configure(text=msg, fg=ERROR)
        else:
            self.bar.configure(value=1, maximum=1)
            self.open_button.pack(side="right")
            msg = f"共 {value['files']:,} 个文件，{value['pages']:,} 页。"
            msg += "已重建书签。" if operation == "verify" else "已添加书签，无需再次核对。"
            warning = ""
            if operation == "export" and value.get("warnings"):
                warning = f"其中 {value['warnings']:,} 个文件仅记录了起点。"
            self.status.configure(text=msg + warning, fg=TEAL)
            if messagebox.askyesno("导出完成", f"{msg}{warning}\n\n{self.saved}\n\n现在打开 PDF 吗？",
                                   parent=self.root):
                self.open_result()

    def open_result(self):
        try:
            if self.saved:
                os.startfile(str(self.saved))
        except OSError as exc:
            messagebox.showerror("未能打开 PDF", f"{self.saved}\n\n{exc}", parent=self.root)

    def close(self):
        if self.busy in ("export", "verify"):
            messagebox.showinfo("正在处理", "请在任务完成后关闭窗口。", parent=self.root)
            return
        self.root.destroy()


def main(args: list[str]):
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (OSError, AttributeError):
            ctypes.windll.user32.SetProcessDPIAware()
    root = tk.Tk()
    app = App(root, args)
    app.root.mainloop()
