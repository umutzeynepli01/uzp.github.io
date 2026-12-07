import ctypes
import ctypes.wintypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

import psutil


PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_INFORMATION = 0x0400
HIGH_PERFORMANCE_PLAN = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"

OPTIONAL_SERVICES = (
    (
        "Spooler",
        "Yazdırma Biriktiricisi",
        "Yazıcı kullanmıyorsanız isteğe bağlı olabilir.",
    ),
    (
        "Fax",
        "Faks",
        "Faks özelliğini kullanmıyorsanız isteğe bağlı olabilir.",
    ),
    (
        "XblAuthManager",
        "Xbox Live Kimlik Doğrulama",
        "Xbox uygulaması veya Xbox Live kullanmıyorsanız değerlendirin.",
    ),
    (
        "XblGameSave",
        "Xbox Live Oyun Kaydetme",
        "Xbox oyun kayıtlarını kullanmıyorsanız değerlendirin.",
    ),
    (
        "XboxNetApiSvc",
        "Xbox Live Ağ Hizmeti",
        "Xbox çevrimiçi özelliklerini kullanmıyorsanız değerlendirin.",
    ),
    (
        "XboxGipSvc",
        "Xbox Aksesuar Yönetimi",
        "Xbox aksesuarı kullanmıyorsanız değerlendirin.",
    ),
)


def startup_script_path():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise OSError("Windows başlangıç klasörü bulunamadı.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Memory Clean.vbs"


def set_startup_enabled(enabled):
    if os.name != "nt":
        raise OSError("Otomatik başlatma yalnızca Windows'ta kullanılabilir.")

    path = startup_script_path()
    if not enabled:
        if path.exists():
            path.unlink()
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    python_path = sys.executable.replace('"', '""')
    script_path = str(Path(__file__).resolve()).replace('"', '""')
    startup_script = (
        'Set WshShell = CreateObject("WScript.Shell")\n'
        'WshShell.Run Chr(34) & "' + python_path + '" & Chr(34) & " " & '
        'Chr(34) & "' + script_path + '" & Chr(34) & " --minimized", 0, False\n'
    )
    path.write_text(startup_script, encoding="utf-16")


def power_plan_backup_path():
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise OSError("Kullanıcı uygulama verileri klasörü bulunamadı.")
    return Path(appdata) / "MemoryClean" / "power_plan_backup.json"


def active_power_plan():
    result = subprocess.run(
        ["powercfg", "/getactivescheme"],
        check=True,
        capture_output=True,
        text=True,
    )
    match = re.search(
        r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}",
        result.stdout,
    )
    if match is None:
        raise RuntimeError("Etkin Windows güç planı belirlenemedi.")
    return match.group(0).lower()


def enable_high_performance_plan():
    backup_path = power_plan_backup_path()
    current_plan = active_power_plan()
    if current_plan == HIGH_PERFORMANCE_PLAN:
        return "Yüksek Performans planı zaten etkin."

    backup_path.parent.mkdir(parents=True, exist_ok=True)
    if not backup_path.exists():
        backup_path.write_text(
            json.dumps({"previous_power_plan": current_plan}),
            encoding="utf-8",
        )

    subprocess.run(
        ["powercfg", "/setactive", HIGH_PERFORMANCE_PLAN],
        check=True,
        capture_output=True,
        text=True,
    )
    return "Yüksek Performans planı etkinleştirildi."


def restore_power_plan():
    backup_path = power_plan_backup_path()
    if not backup_path.exists():
        raise FileNotFoundError("Geri yüklenecek önceki güç planı kaydı yok.")

    backup = json.loads(backup_path.read_text(encoding="utf-8"))
    previous_plan = backup["previous_power_plan"]
    if re.fullmatch(
        r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}",
        previous_plan,
    ) is None:
        raise ValueError("Kaydedilen güç planı kimliği geçersiz.")

    subprocess.run(
        ["powercfg", "/setactive", previous_plan],
        check=True,
        capture_output=True,
        text=True,
    )
    backup_path.unlink()
    return "Önceki güç planı geri yüklendi."


def get_working_set(pid):
    try:
        process = psutil.Process(pid)
        return process.memory_info().rss
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return 0


def empty_working_set(pid):
    if os.name != "nt":
        return False

    process_handle = ctypes.windll.kernel32.OpenProcess(
        PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION,
        False,
        pid,
    )
    if not process_handle:
        return False

    try:
        return bool(ctypes.windll.psapi.EmptyWorkingSet(process_handle))
    finally:
        ctypes.windll.kernel32.CloseHandle(process_handle)


def format_bytes(value):
    if value < 1024:
        return f"{value} B"
    units = ("KB", "MB", "GB", "TB")
    amount = float(value)
    for unit in units:
        amount /= 1024
        if amount < 1024:
            return f"{amount:.1f} {unit}"
    return f"{amount:.1f} PB"


def analyze_cpu_processes(sample_seconds=0.6, limit=5):
    processes = []
    for process in psutil.process_iter(["pid", "name"]):
        if process.info["pid"] == 0:
            continue
        try:
            process.cpu_percent(interval=None)
            processes.append(
                (process, process.info["pid"], process.info["name"] or "Bilinmeyen")
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    time.sleep(sample_seconds)
    measurements = []
    for process, pid, name in processes:
        try:
            measurements.append(
                {
                    "pid": pid,
                    "name": name,
                    "cpu": process.cpu_percent(interval=None),
                    "memory": process.memory_info().rss,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue

    return sorted(measurements, key=lambda item: item["cpu"], reverse=True)[:limit]


def inspect_optional_services():
    if os.name != "nt":
        raise OSError("Windows hizmet incelemesi yalnızca Windows'ta kullanılabilir.")

    status_names = {
        "running": "Çalışıyor",
        "stopped": "Durdurulmuş",
        "start_pending": "Başlatılıyor",
        "stop_pending": "Durduruluyor",
        "paused": "Duraklatıldı",
    }
    start_type_names = {
        "automatic": "Otomatik",
        "manual": "El ile",
        "disabled": "Devre dışı",
        "automatic delayed": "Gecikmeli",
    }
    services = []

    for service_name, display_name, note in OPTIONAL_SERVICES:
        try:
            info = psutil.win_service_get(service_name).as_dict()
        except psutil.NoSuchProcess:
            continue
        except psutil.AccessDenied:
            services.append(
                {
                    "name": display_name,
                    "status": "Erişim reddedildi",
                    "start_type": "Bilinmiyor",
                    "note": note,
                }
            )
            continue

        services.append(
            {
                "name": info["display_name"] or display_name,
                "status": status_names.get(info["status"], info["status"]),
                "start_type": start_type_names.get(
                    info["start_type"],
                    info["start_type"],
                ),
                "note": note,
            }
        )

    return services


class MemoryCleanApp:
    def __init__(self, root, start_minimized=False):
        self.root = root
        self.root.title("Memory Clean")
        self.root.geometry("560x560")
        self.root.resizable(False, False)
        self.running = False
        self.auto_job = None
        self.memory_job = None

        style = ttk.Style()
        style.theme_use("vista")
        psutil.cpu_percent(interval=None)

        notebook = ttk.Notebook(root)
        notebook.pack(fill="both", expand=True, padx=12, pady=12)

        main_tab = ttk.Frame(notebook, padding=18)
        settings_tab = ttk.Frame(notebook, padding=22)
        about_tab = ttk.Frame(notebook, padding=22)
        performance_tab = ttk.Frame(notebook, padding=22)

        notebook.add(main_tab, text="Bellek")
        notebook.add(settings_tab, text="Ayarlar")
        notebook.add(about_tab, text="Hakkında")
        notebook.add(performance_tab, text="Windows")

        title = ttk.Label(
            main_tab,
            text="Memory Clean",
            font=("Segoe UI", 22, "bold"),
        )
        title.pack(pady=(0, 14))

        self.percent_label = ttk.Label(
            main_tab,
            text="RAM: --",
            font=("Segoe UI", 12),
        )
        self.percent_label.pack()

        self.ram_bar = ttk.Progressbar(
            main_tab,
            length=340,
            mode="determinate",
        )
        self.ram_bar.pack(pady=(8, 4))

        self.detail_label = ttk.Label(
            main_tab,
            text="Kullanilan: --  /  Toplam: --",
            justify="center",
        )
        self.detail_label.pack(pady=(0, 18))

        self.cpu_percent_label = ttk.Label(
            main_tab,
            text="İşlemci: --",
            font=("Segoe UI", 12),
        )
        self.cpu_percent_label.pack()

        self.cpu_bar = ttk.Progressbar(
            main_tab,
            length=340,
            mode="determinate",
        )
        self.cpu_bar.pack(pady=(8, 18))

        self.clean_button = ttk.Button(
            main_tab,
            text="Belleği Temizle",
            command=self.start_clean,
        )
        self.clean_button.pack(ipady=8, fill="x")

        self.cpu_optimize_button = ttk.Button(
            main_tab,
            text="CPU'yu Optimize Et",
            command=self.optimize_cpu,
        )
        self.cpu_optimize_button.pack(ipady=6, fill="x", pady=(8, 0))

        self.services_button = ttk.Button(
            main_tab,
            text="Hizmetleri İncele",
            command=self.review_services,
        )
        self.services_button.pack(ipady=6, fill="x", pady=(8, 0))

        self.auto_option = tk.StringVar(value="Kapalı")
        self.refresh_option = tk.StringVar(value="2 saniye")
        self.confirm_option = tk.BooleanVar(value=True)
        startup_enabled = os.name == "nt" and startup_script_path().exists()
        self.startup_option = tk.BooleanVar(value=startup_enabled)

        self.status_label = ttk.Label(
            main_tab,
            text="Hazır",
            foreground="#555555",
            anchor="center",
        )
        self.status_label.pack(fill="x", pady=(14, 0))

        self.build_settings_tab(settings_tab)
        self.build_about_tab(about_tab)
        self.build_performance_tab(performance_tab)

        self.update_memory()
        if start_minimized:
            self.root.after_idle(self.root.iconify)

    def build_settings_tab(self, parent):
        ttk.Label(
            parent,
            text="Ayarlar",
            font=("Segoe UI", 18, "bold"),
        ).pack(anchor="w", pady=(0, 18))

        auto_row = ttk.Frame(parent)
        auto_row.pack(fill="x", pady=8)
        ttk.Label(auto_row, text="Otomatik temizleme aralığı").pack(side="left")
        auto_box = ttk.Combobox(
            auto_row,
            textvariable=self.auto_option,
            values=("Kapalı", "5 dk", "15 dk", "30 dk"),
            state="readonly",
            width=12,
        )
        auto_box.pack(side="right")
        auto_box.bind("<<ComboboxSelected>>", self.configure_auto_clean)

        refresh_row = ttk.Frame(parent)
        refresh_row.pack(fill="x", pady=8)
        ttk.Label(refresh_row, text="RAM bilgisi yenileme süresi").pack(side="left")
        refresh_box = ttk.Combobox(
            refresh_row,
            textvariable=self.refresh_option,
            values=("1 saniye", "2 saniye", "5 saniye"),
            state="readonly",
            width=12,
        )
        refresh_box.pack(side="right")
        refresh_box.bind("<<ComboboxSelected>>", self.configure_refresh)

        confirm_row = ttk.Frame(parent)
        confirm_row.pack(fill="x", pady=12)
        ttk.Checkbutton(
            confirm_row,
            text="Belleği temizlemeden önce onay iste",
            variable=self.confirm_option,
        ).pack(anchor="w")

        ttk.Checkbutton(
            parent,
            text="Windows açılışında küçültülmüş başlat",
            variable=self.startup_option,
            command=self.configure_startup,
        ).pack(anchor="w", pady=(2, 8))

        ttk.Separator(parent).pack(fill="x", pady=15)
        ttk.Label(
            parent,
            text="Not: Temizleme işlemi erişilebilen Windows süreçlerinin\n"
                 "çalışma belleğini azaltmaya yardımcı olur.",
            foreground="#666666",
            justify="left",
        ).pack(anchor="w")

    def configure_startup(self):
        enabled = self.startup_option.get()
        try:
            set_startup_enabled(enabled)
        except OSError as error:
            self.startup_option.set(not enabled)
            messagebox.showerror(
                "Başlangıç ayarı değiştirilemedi",
                str(error),
                parent=self.root,
            )

    def build_performance_tab(self, parent):
        ttk.Label(
            parent,
            text="Windows Performans Ayarları",
            font=("Segoe UI", 18, "bold"),
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(
            parent,
            text="Her ayar ayrı uygulanır. Güç planını geri alabilirsiniz; "
                 "diğer ayarlar Windows'un kendi ekranlarında açılır.",
            wraplength=480,
            justify="left",
        ).pack(anchor="w", pady=(0, 18))

        self.power_button = ttk.Button(
            parent,
            text="Yüksek Performans güç planını uygula",
            command=self.apply_high_performance_plan,
        )
        self.power_button.pack(fill="x", ipady=5, pady=4)

        self.restore_power_button = ttk.Button(
            parent,
            text="Önceki güç planını geri yükle",
            command=self.undo_power_plan,
        )
        self.restore_power_button.pack(fill="x", ipady=5, pady=4)
        self.restore_power_button.config(
            state="normal" if power_plan_backup_path().exists() else "disabled"
        )

        ttk.Separator(parent).pack(fill="x", pady=12)

        ttk.Button(
            parent,
            text="Görsel efekt ayarlarını aç",
            command=lambda: self.open_windows_setting("SystemPropertiesPerformance.exe"),
        ).pack(fill="x", ipady=5, pady=4)
        ttk.Button(
            parent,
            text="Başlangıç uygulamalarını yönet",
            command=lambda: self.open_windows_setting("ms-settings:startupapps"),
        ).pack(fill="x", ipady=5, pady=4)
        ttk.Button(
            parent,
            text="Hizmetler'i aç (Yazdırma / Faks)",
            command=lambda: self.open_windows_setting("services.msc"),
        ).pack(fill="x", ipady=5, pady=4)

        ttk.Label(
            parent,
            text="Görsel efektler ve başlangıç uygulamaları Windows'ta "
                 "elle değiştirilir. Hizmetleri değiştirmek için yönetici "
                 "izni gerekebilir; yalnızca kullanmadığınız özellikleri kapatın.",
            foreground="#666666",
            wraplength=480,
            justify="left",
        ).pack(anchor="w", pady=(16, 0))

        self.performance_status = ttk.Label(
            parent,
            text="Ayarlar değiştirilmedi.",
            foreground="#555555",
            wraplength=480,
        )
        self.performance_status.pack(anchor="w", pady=(12, 0))

    def apply_high_performance_plan(self):
        answer = messagebox.askyesno(
            "Güç planını değiştir",
            "Yüksek Performans planı daha fazla enerji tüketebilir. "
            "Mevcut plan kaydedilecek ve geri alınabilir. Devam edilsin mi?",
            parent=self.root,
        )
        if not answer:
            return

        try:
            status = enable_high_performance_plan()
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            messagebox.showerror("Güç planı değiştirilemedi", str(error), parent=self.root)
            return

        self.performance_status.config(text=status)
        self.restore_power_button.config(state="normal")

    def undo_power_plan(self):
        answer = messagebox.askyesno(
            "Güç planını geri yükle",
            "Kaydedilmiş önceki Windows güç planı geri yüklensin mi?",
            parent=self.root,
        )
        if not answer:
            return

        try:
            status = restore_power_plan()
        except (
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            json.JSONDecodeError,
            subprocess.SubprocessError,
        ) as error:
            messagebox.showerror("Güç planı geri yüklenemedi", str(error), parent=self.root)
            return

        self.performance_status.config(text=status)
        self.restore_power_button.config(state="disabled")

    def open_windows_setting(self, target):
        try:
            os.startfile(target)
            self.performance_status.config(
                text=f"Windows ayarı açıldı: {target}"
            )
        except OSError as error:
            messagebox.showerror(
                "Windows ayarı açılamadı",
                str(error),
                parent=self.root,
            )

    def build_about_tab(self, parent):
        ttk.Label(
            parent,
            text="Memory Clean",
            font=("Segoe UI", 20, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        ttk.Label(
            parent,
            text="Sürüm 1.1",
            foreground="#666666",
        ).pack(anchor="w", pady=(0, 18))

        ttk.Label(
            parent,
            text="Windows için hafif bellek izleme ve temizleme uygulaması.",
            wraplength=330,
            justify="left",
        ).pack(anchor="w", pady=(0, 16))

        ttk.Separator(parent).pack(fill="x", pady=8)

        ttk.Label(
            parent,
            text="Geliştirme",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", pady=(12, 4))
        ttk.Label(parent, text="Geliştirici: Umut Zeynepli").pack(anchor="w")
        ttk.Label(parent, text="Teknoloji: Python & Tkinter").pack(anchor="w")

        ttk.Label(
            parent,
            text="Bağlantılar",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", pady=(14, 4))

        self.add_link(
            parent,
            "Instagram: @umutzeynepli33",
            "https://www.instagram.com/umutzeynepli33/",
        )
        self.add_link(
            parent,
            "GitHub: umut zeynepli",
            "https://github.com/umutzeynepli01",
        )

        ttk.Label(
            parent,
            text="Özellikler",
            font=("Segoe UI", 11, "bold"),
        ).pack(anchor="w", pady=(14, 4))
        ttk.Label(
            parent,
            text="• Anlık RAM takibi\n"
                 "• Canlı işlemci kullanımı takibi\n"
                 "• Manuel bellek temizleme\n"
                 "• Otomatik temizleme\n"
                 "• Ayarlanabilir yenileme aralığı",
            justify="left",
        ).pack(anchor="w")

    def add_link(self, parent, label, url):
        link = ttk.Label(parent, text=label, foreground="#0563C1", cursor="hand2")
        link.pack(anchor="w", pady=2)
        link.bind("<Button-1>", lambda event: self.open_link(url))

    def open_link(self, url):
        try:
            if not webbrowser.open(url, new=2):
                raise OSError("Bağlantı varsayılan tarayıcıda açılamadı.")
        except OSError as error:
            messagebox.showerror("Bağlantı açılamadı", str(error), parent=self.root)

    def update_memory(self):
        memory = psutil.virtual_memory()
        cpu_percent = psutil.cpu_percent(interval=None)
        self.percent_label.config(text=f"RAM: %{memory.percent:.0f}")
        self.ram_bar["value"] = memory.percent
        self.cpu_percent_label.config(text=f"İşlemci: %{cpu_percent:.0f}")
        self.cpu_bar["value"] = cpu_percent
        self.detail_label.config(
            text=(
                f"Kullanılan: {format_bytes(memory.used)}"
                f"  /  Toplam: {format_bytes(memory.total)}"
            )
        )
        seconds = {
            "1 saniye": 1,
            "5 saniye": 5,
        }.get(self.refresh_option.get(), 2)
        self.memory_job = self.root.after(seconds * 1000, self.update_memory)

    def configure_refresh(self, event=None):
        if self.memory_job is not None:
            self.root.after_cancel(self.memory_job)
            self.memory_job = None
        self.update_memory()

    def start_clean(self):
        if self.running:
            return
        if self.confirm_option.get():
            answer = messagebox.askyesno(
                "Belleği Temizle",
                "Erişilebilen süreçlerin çalışma belleğini temizlemek istiyor musunuz?",
                parent=self.root,
            )
            if not answer:
                return

        self.running = True
        self.clean_button.config(state="disabled")
        self.status_label.config(text="Bellek temizleniyor...")
        threading.Thread(target=self.clean_memory, daemon=True).start()

    def clean_memory(self):
        own_pid = os.getpid()
        before = sum(
            get_working_set(process.pid)
            for process in psutil.process_iter(["pid"])
            if process.pid not in (0, 4, own_pid)
        )

        cleaned = 0
        for process in psutil.process_iter(["pid", "name"]):
            pid = process.pid
            if pid in (0, 4, own_pid):
                continue
            if empty_working_set(pid):
                cleaned += 1

        empty_working_set(own_pid)

        after = sum(
            get_working_set(process.pid)
            for process in psutil.process_iter(["pid"])
            if process.pid not in (0, 4, own_pid)
        )
        freed = max(0, before - after)
        self.root.after(
            0,
            lambda: self.clean_finished(cleaned, freed),
        )

    def clean_finished(self, cleaned, freed):
        self.running = False
        self.clean_button.config(state="normal")
        self.status_label.config(
            text=f"Tamamlandı • {cleaned} süreç • Tahmini {format_bytes(freed)} temizlendi"
        )

    def optimize_cpu(self):
        self.cpu_optimize_button.config(state="disabled")
        self.status_label.config(text="CPU kullanımı analiz ediliyor...")
        threading.Thread(target=self.collect_cpu_analysis, daemon=True).start()

    def collect_cpu_analysis(self):
        measurements = analyze_cpu_processes()
        self.root.after(0, lambda: self.show_cpu_analysis(measurements))

    def show_cpu_analysis(self, measurements):
        self.cpu_optimize_button.config(state="normal")
        self.status_label.config(text="CPU analizi tamamlandı")

        dialog = tk.Toplevel(self.root)
        dialog.title("CPU Analizi")
        dialog.geometry("520x330")
        dialog.resizable(False, False)
        dialog.transient(self.root)

        ttk.Label(
            dialog,
            text="En çok CPU kullanan süreçler",
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor="w", padx=16, pady=(16, 8))

        columns = ("name", "pid", "cpu", "memory")
        table = ttk.Treeview(dialog, columns=columns, show="headings", height=7)
        table.heading("name", text="Süreç")
        table.heading("pid", text="PID")
        table.heading("cpu", text="CPU")
        table.heading("memory", text="Bellek")
        table.column("name", width=220, anchor="w")
        table.column("pid", width=60, anchor="center")
        table.column("cpu", width=80, anchor="center")
        table.column("memory", width=100, anchor="center")
        table.pack(fill="x", padx=16)

        if measurements:
            for item in measurements:
                table.insert(
                    "",
                    "end",
                    values=(
                        item["name"],
                        item["pid"],
                        f'{item["cpu"]:.1f}%',
                        format_bytes(item["memory"]),
                    ),
                )
        else:
            ttk.Label(
                dialog,
                text="Ölçülebilir süreç bulunamadı.",
            ).pack(anchor="w", padx=16, pady=8)

        ttk.Label(
            dialog,
            text="Bu analiz uygulamaları kapatmaz. Kullanmadığınız uygulamaları\n"
                 "kendiniz kapatmanız CPU kullanımını azaltabilir.",
            wraplength=480,
            justify="left",
        ).pack(anchor="w", padx=16, pady=12)

    def review_services(self):
        self.services_button.config(state="disabled")
        self.status_label.config(text="İsteğe bağlı hizmetler inceleniyor...")
        threading.Thread(target=self.collect_service_review, daemon=True).start()

    def collect_service_review(self):
        try:
            services = inspect_optional_services()
        except (OSError, psutil.Error) as error:
            self.root.after(0, lambda error=error: self.show_service_error(error))
            return
        self.root.after(0, lambda: self.show_service_review(services))

    def show_service_error(self, error):
        self.services_button.config(state="normal")
        self.status_label.config(text="Hizmet incelemesi tamamlanamadı")
        messagebox.showerror(
            "Hizmetler incelenemedi",
            str(error),
            parent=self.root,
        )

    def show_service_review(self, services):
        self.services_button.config(state="normal")
        self.status_label.config(text="Hizmet incelemesi tamamlandı")

        dialog = tk.Toplevel(self.root)
        dialog.title("İsteğe Bağlı Windows Hizmetleri")
        dialog.geometry("760x390")
        dialog.minsize(620, 320)
        dialog.transient(self.root)

        ttk.Label(
            dialog,
            text="İsteğe bağlı olabilecek hizmetler",
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor="w", padx=16, pady=(16, 6))
        ttk.Label(
            dialog,
            text="Yalnızca ilgili özelliği kullanmıyorsanız değerlendirin. "
                 "Bu araç hizmetleri değiştirmez.",
            wraplength=720,
            justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 10))

        columns = ("name", "status", "start_type", "note")
        table = ttk.Treeview(dialog, columns=columns, show="headings", height=7)
        table.heading("name", text="Hizmet")
        table.heading("status", text="Durum")
        table.heading("start_type", text="Başlangıç")
        table.heading("note", text="Ne zaman isteğe bağlı?")
        table.column("name", width=190, anchor="w")
        table.column("status", width=100, anchor="center")
        table.column("start_type", width=100, anchor="center")
        table.column("note", width=340, anchor="w")
        table.pack(fill="both", expand=True, padx=16)

        if services:
            for service in services:
                table.insert(
                    "",
                    "end",
                    values=(
                        service["name"],
                        service["status"],
                        service["start_type"],
                        service["note"],
                    ),
                )
        else:
            ttk.Label(
                dialog,
                text="İsteğe bağlı hizmet adayları bulunamadı.",
            ).pack(anchor="w", padx=16, pady=8)

        ttk.Label(
            dialog,
            text="Windows Update, güvenlik, ses, ağ ve sistem hizmetlerini "
                 "devre dışı bırakmayın.",
            foreground="#8B1A1A",
            wraplength=720,
            justify="left",
        ).pack(anchor="w", padx=16, pady=12)

    def configure_auto_clean(self, event=None):
        if self.auto_job is not None:
            self.root.after_cancel(self.auto_job)
            self.auto_job = None

        minutes = {
            "5 dk": 5,
            "15 dk": 15,
            "30 dk": 30,
        }.get(self.auto_option.get())

        if minutes:
            self.auto_job = self.root.after(
                minutes * 60 * 1000,
                self.auto_clean_cycle,
            )
            self.status_label.config(
                text=f"Otomatik temizleme aktif: {minutes} dk"
            )

    def auto_clean_cycle(self):
        self.auto_job = None
        if not self.running:
            self.start_clean()

        minutes = {
            "5 dk": 5,
            "15 dk": 15,
            "30 dk": 30,
        }.get(self.auto_option.get())
        if minutes:
            self.auto_job = self.root.after(
                minutes * 60 * 1000,
                self.auto_clean_cycle,
            )


if __name__ == "__main__":
    start_minimized = "--minimized" in sys.argv[1:]
    root = tk.Tk()
    app = MemoryCleanApp(root, start_minimized=start_minimized)
    root.mainloop()
