# ==============================================================================
# VERIFICADOR DE SAÚDE
# ==============================================================================
import sys
import os

def mostrar_erro_fatal(biblioteca_faltando):
    import tkinter
    from tkinter import messagebox
    root = tkinter.Tk()
    root.withdraw()
    comando = f"py -m pip install {biblioteca_faltando}"
    messagebox.showerror("Erro de Instalação", 
                         f"Falta biblioteca: '{biblioteca_faltando}'\n\nCMD:\n{comando}")
    sys.exit()

try: import customtkinter as ctk
except ImportError: mostrar_erro_fatal("customtkinter")
try: import requests
except ImportError: mostrar_erro_fatal("requests")
try: import PIL
except ImportError: mostrar_erro_fatal("pillow")
try: import pystray
except ImportError: mostrar_erro_fatal("pystray")
try: import openrgb
except ImportError: mostrar_erro_fatal("openrgb-python")

# ==============================================================================
# INÍCIO DO PROGRAMA
# ==============================================================================
import tkinter.colorchooser
import threading
import time
import json
import psutil
import re
import ctypes
from pathlib import Path
from PIL import Image, ImageDraw
from openrgb import OpenRGBClient
from openrgb.utils import RGBColor
from http.server import BaseHTTPRequestHandler, HTTPServer
import traceback
from datetime import datetime

HAS_GPU_LIB = False
try: 
    import pynvml
    HAS_GPU_LIB = True
except: pass

# CONFIGURAÇÕES
DIRETORIO_ATUAL = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(DIRETORIO_ATUAL, "config_led.json")

DEFAULT_CONFIG = {
    "brilho": 0.3,
    "cor_steam": "#00FF00",  
    "cor_opera": "#00FF00",
    "cor_cpu": "#0000FF",     
    "cor_temp": "#FF4500",    
    "cor_fundo": "#000000",   
    "cor_sucesso": "#00FF00", 
    "monitorar_gpu": False,   
    "mostrar_load": True,
    "modo_carrossel": True,   
    "tempo_carrossel": 5,
    "inverter_direcao": True,
    "zona_index": 1,
    "led_inicial": 11,
    "steam_path": r"C:\Program Files (x86)\Steam\steamapps",
    "velocidade_max_internet": 50.0
}

estado = DEFAULT_CONFIG.copy()
DADOS_OPERA = {"ativo": False, "progresso": 0}
app_rodando = True
modo_teste_cor = False
cor_teste_temp = "#FFFFFF"
log_msg = [] 
status_texto_global = "INICIANDO..."

def log(texto):
    try:
        timestamp = datetime.now().strftime("%H:%M:%S")
        log_msg.append(f"[{timestamp}] {texto}")
        if len(log_msg) > 50: log_msg.pop(0)
    except: pass

def carregar_config():
    global estado
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                salvo = json.load(f)
                estado.update(salvo)
        except: pass

def salvar_config():
    for _ in range(5):
        try:
            with open(CONFIG_FILE, "w") as f: json.dump(estado, f, indent=4)
            return
        except: time.sleep(0.1)

def hex_to_rgb(hex_code):
    h = hex_code.lstrip('#')
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

def conectar_openrgb():
    try:
        client = OpenRGBClient()
        if not client.devices: return None
        for device in client.devices:
            if "ASUS" in device.name: return device
        return client.devices[0]
    except: return None

def iniciar_sensores():
    if HAS_GPU_LIB:
        try: pynvml.nvmlInit()
        except: pass

def ler_ohm_cpu_temp():
    try:
        r = requests.get('http://127.0.0.1:8085/data.json', timeout=0.2)
        data = r.json()
        children_pc = data['Children'][0]['Children']
        for hardware in children_pc:
            if 'cpu' in hardware['ImageURL'].lower() or 'intel' in hardware['Text'].lower() or 'amd' in hardware['Text'].lower():
                for sensor_group in hardware['Children']:
                    if sensor_group['Text'] == 'Temperatures':
                        for sensor in sensor_group['Children']:
                            name = sensor['Text'].lower()
                            if 'package' in name or 'core' in name:
                                return float(sensor['Value'].replace(' °C', '').replace(',', '.'))
        return 0
    except: return 0

def ler_dados_sistema():
    load_final = 0; temp_final = 0
    if estado["monitorar_gpu"] and HAS_GPU_LIB:
        try:
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            util = pynvml.nvmlDeviceGetUtilizationRates(handle)
            load_final = util.gpu
            temp_final = pynvml.nvmlDeviceGetTemperature(handle, 0)
            return (load_final, temp_final)
        except: pass
    try: load_final = psutil.cpu_percent(interval=None)
    except: load_final = 0
    temp_final = ler_ohm_cpu_temp()
    return (load_final, temp_final)

# --- SERVIDOR OPERA (8086) ---
class ReceptorOpera(BaseHTTPRequestHandler):
    def log_message(self, format, *args): return 
    def do_POST(self):
        try:
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            dados = json.loads(post_data.decode('utf-8'))
            DADOS_OPERA["ativo"] = dados.get("ativo", False)
            DADOS_OPERA["progresso"] = dados.get("progresso", 0)
        except: pass
        self.send_response(200); self.end_headers()

class MyHTTPServer(HTTPServer): allow_reuse_address = True 
def iniciar_servidor_opera():
    try:
        server = MyHTTPServer(('127.0.0.1', 8086), ReceptorOpera)
        log("Plugin Opera: OK (Porta 8086)")
        server.serve_forever()
    except Exception as e: log(f"Erro Plugin: {e}")

# --- ESPIÃO STEAM ---
class SteamProcessSpy:
    def __init__(self):
        self.pid = None; self.last_write_bytes = 0; self.is_writing_disk = False; self.last_check = 0
    def check_activity(self):
        now = time.time()
        if (now - self.last_check) < 1.0: return self.is_writing_disk
        self.last_check = now
        try:
            if self.pid is None:
                for proc in psutil.process_iter(['pid', 'name']):
                    if proc.info['name'] == 'steam.exe':
                        self.pid = proc.info['pid']
                        try: self.last_write_bytes = psutil.Process(self.pid).io_counters().write_bytes
                        except: pass
                        break
            if self.pid is None: self.is_writing_disk = False; return False
            try:
                proc = psutil.Process(self.pid)
                current_write = proc.io_counters().write_bytes
                delta = current_write - self.last_write_bytes
                self.last_write_bytes = current_write
                if delta > 50000: self.is_writing_disk = True
                else: self.is_writing_disk = False
            except psutil.NoSuchProcess: self.pid = None; self.is_writing_disk = False
        except: self.is_writing_disk = False
        return self.is_writing_disk

# --- MONITOR STEAM ---
class SteamData:
    def __init__(self):
        self.total_bytes = 0; self.baixado_base = 0; self.estimativa_extra = 0
        self.nome_jogo = ""; self.existe_incompleto = False; self.ultimo_valor_lido = -1
    def somar_estimativa(self, bytes_rede): self.estimativa_extra += bytes_rede
    
    # Função para limpar dados após sucesso
    def reset_data(self):
        self.estimativa_extra = 0
        self.existe_incompleto = False

    def ler_arquivo(self):
        path = estado["steam_path"]
        try:
            if not os.path.exists(path): self.existe_incompleto = False; return 
            arquivos = [os.path.join(path, f) for f in os.listdir(path) if f.endswith(".acf")]
            if not arquivos: self.existe_incompleto = False; return 
            arquivos.sort(key=lambda x: os.path.getmtime(x), reverse=True)
            melhor = None
            for arq in arquivos:
                if (time.time() - os.path.getmtime(arq)) > 172800: continue
                with open(arq, 'r', encoding='utf-8', errors='ignore') as f:
                    c = f.read()
                    total_m = re.search(r'"BytesToDownload"\s+"(\d+)"', c)
                    baixado_m = re.search(r'"BytesDownloaded"\s+"(\d+)"', c)
                    nome_m = re.search(r'"name"\s+"(.*?)"', c)
                    if total_m and baixado_m and nome_m:
                        total = int(total_m.group(1)); baixado = int(baixado_m.group(1)); nome = nome_m.group(1)
                        if total > 0 and baixado < total: melhor = (nome, total, baixado); break 
            if melhor:
                c_nome, c_total, c_baixado = melhor
                if c_baixado != self.ultimo_valor_lido:
                    self.baixado_base = c_baixado; self.estimativa_extra = 0; self.ultimo_valor_lido = c_baixado
                self.total_bytes = c_total; self.nome_jogo = c_nome; self.existe_incompleto = True
            else: self.existe_incompleto = False
        except: self.existe_incompleto = False
    def get_progresso_visual(self):
        if self.total_bytes == 0: return 0
        bytes_visuais = self.baixado_base + (self.estimativa_extra * 0.9)
        perc = (bytes_visuais / self.total_bytes) * 100
        if perc > 99.0: perc = 99.0
        return perc

# --- VISUAL E LÓGICA ---
def aplicar_brilho(tup):
    fator = estado["brilho"]
    return RGBColor(int(tup[0]*fator), int(tup[1]*fator), int(tup[2]*fator))

def animar_sucesso_breathing(zone):
    log("Download Finalizado!")
    cor_base_tuple = hex_to_rgb(estado["cor_sucesso"])
    total = len(zone.leds)
    
    # Animação "Breathing" Lenta e Suave
    for i in range(3):
        for val in range(5, 100, 4):
            f = val / 100.0 * estado["brilho"]
            c = RGBColor(int(cor_base_tuple[0]*f), int(cor_base_tuple[1]*f), int(cor_base_tuple[2]*f))
            zone.set_colors([c] * total); time.sleep(0.015) 
        for val in range(100, 5, -4):
            f = val / 100.0 * estado["brilho"]
            c = RGBColor(int(cor_base_tuple[0]*f), int(cor_base_tuple[1]*f), int(cor_base_tuple[2]*f))
            zone.set_colors([c] * total); time.sleep(0.015) 
    time.sleep(0.5)

def calcular_barra_temperatura(temp_celsius):
    min_temp = 35; max_temp = 90
    if temp_celsius < 1: return 0 
    if temp_celsius < min_temp: return 5 
    if temp_celsius >= max_temp: return 100
    return ((temp_celsius - min_temp) / (max_temp - min_temp)) * 100

def loop_principal_leds():
    global app_rodando, modo_teste_cor, cor_teste_temp, status_texto_global
    iniciar_sensores()
    steam_data = SteamData()
    steam_spy = SteamProcessSpy()
    last_net = psutil.net_io_counters().bytes_recv
    timer_lento = 0; visual_suave = 0.0
    prev_mode = "CPU"; prev_progresso = 0.0
    timer_carrossel = time.time(); exibindo_temperatura = False
    opera_last_active_time = 0

    time.sleep(2.0)
    log("Loop V74 (Success Reset) iniciado.")

    while app_rodando:
        try:
            device = conectar_openrgb()
            if not device: 
                status_texto_global = "ERRO: SEM OPENRGB"
                time.sleep(3); continue
            
            try:
                if len(device.zones) > estado["zona_index"]: zone = device.zones[estado["zona_index"]]
                else: zone = device.zones[0]
            except: time.sleep(3); continue

            while app_rodando:
                try:
                    if modo_teste_cor:
                        status_texto_global = "TESTANDO COR..."
                        c_teste = aplicar_brilho(hex_to_rgb(cor_teste_temp))
                        zone.set_colors([c_teste] * len(zone.leds))
                        time.sleep(0.1); continue

                    now_net = psutil.net_io_counters().bytes_recv
                    delta = now_net - last_net; last_net = now_net
                    vel_mb = (delta / 1024 / 1024) * 10 
                    
                    if (time.time() - timer_lento) > 1.0:
                        steam_data.ler_arquivo(); timer_lento = time.time()

                    load_sys, temp_sys = ler_dados_sistema()
                    is_steam_writing = steam_spy.check_activity()

                    if estado["modo_carrossel"]:
                        if (time.time() - timer_carrossel) > estado["tempo_carrossel"]:
                            exibindo_temperatura = not exibindo_temperatura; timer_carrossel = time.time()
                    else: exibindo_temperatura = False

                    modo_atual = "SISTEMA"; progresso_atual = 0.0; fator_suavidade = 0.02
                    
                    # --- DECISÃO ---
                    if DADOS_OPERA["ativo"]:
                        opera_last_active_time = time.time()
                        modo_atual = "OPERA"; progresso_atual = float(DADOS_OPERA["progresso"]); 
                        fator_suavidade = 0.4
                        status_texto_global = f"OPERA: {progresso_atual:.1f}%"
                        
                    elif (time.time() - opera_last_active_time) < 1.5 and DADOS_OPERA["progresso"] > 80.0:
                        modo_atual = "OPERA"; progresso_atual = 100.0; fator_suavidade = 0.8
                        status_texto_global = "OPERA: FINALIZANDO..."
                        
                    elif steam_data.existe_incompleto and vel_mb > 1.0 and is_steam_writing:
                        modo_atual = "STEAM"; steam_data.somar_estimativa(delta); progresso_atual = steam_data.get_progresso_visual(); 
                        fator_suavidade = 0.2
                        status_texto_global = f"STEAM: {progresso_atual:.1f}%"
                        
                    else:
                        if not estado.get("mostrar_load", True): 
                            modo_atual = "OFF"; progresso_atual = 0
                            status_texto_global = "OCIOSO (OFF)"
                        else:
                            if exibindo_temperatura: 
                                modo_atual = "TEMP"; progresso_atual = calcular_barra_temperatura(temp_sys)
                                status_texto_global = f"TEMP: {temp_sys:.0f}°C"
                            else: 
                                modo_atual = "LOAD"; progresso_atual = load_sys
                                status_texto_global = f"LOAD: {load_sys:.0f}%"

                    # --- TRIGGER SUCESSO ---
                    if (prev_mode == "STEAM" or prev_mode == "OPERA") and (modo_atual == "LOAD" or modo_atual == "TEMP" or modo_atual == "OFF"):
                        if prev_progresso > 85.0: 
                            animar_sucesso_breathing(zone)
                            
                            # REINICIA ESTADOS PARA EVITAR LOOP
                            visual_suave = progresso_atual
                            prev_mode = "LOAD"
                            prev_progresso = 0
                            
                            # ZERA DADOS RESIDUAIS (MANTIDO)
                            steam_data.reset_data()
                            DADOS_OPERA["ativo"] = False
                            DADOS_OPERA["progresso"] = 0
                            
                            continue

                    prev_mode = modo_atual; prev_progresso = progresso_atual

                    cor_hex = estado["cor_cpu"]
                    if modo_atual == "STEAM": cor_hex = estado["cor_steam"]
                    elif modo_atual == "OPERA": cor_hex = estado["cor_opera"]
                    elif modo_atual == "LOAD": cor_hex = estado["cor_cpu"]
                    elif modo_atual == "OFF": cor_hex = estado["cor_fundo"]
                    elif modo_atual == "TEMP":
                        cor_hex = estado["cor_temp"]
                        if temp_sys >= 90:
                            progresso_atual = 100
                            if int(time.time() * 4) % 2 == 0: cor_hex = "#FF0000"
                            else: cor_hex = "#330000"

                    diferenca = progresso_atual - visual_suave
                    visual_suave += diferenca * fator_suavidade
                    if visual_suave < 0: visual_suave = 0
                    if visual_suave > 100: visual_suave = 100

                    # Pintura (Mínimo 1 LED)
                    total = len(zone.leds)
                    visiveis = total - estado["led_inicial"]
                    
                    if visiveis < 1: visiveis = 1 
                    
                    leds_on = int((visual_suave / 100) * visiveis)
                    
                    if leds_on < 1 and modo_atual != "OFF": leds_on = 1

                    c_on = aplicar_brilho(hex_to_rgb(cor_hex))
                    c_off = aplicar_brilho(hex_to_rgb(estado["cor_fundo"]))
                    c_black = RGBColor(0, 0, 0)

                    cores = ([c_on] * leds_on) + ([c_off] * (visiveis - leds_on))
                    if estado["inverter_direcao"]: cores.reverse()
                    final = ([c_black] * estado["led_inicial"]) + cores
                    
                    if len(final) < total: final += [c_off] * (total - len(final))
                    
                    zone.set_colors(final[:total])
                    time.sleep(0.05)
                except Exception: break 
        except Exception: time.sleep(5)

# --- GUI ---
ctk.set_appearance_mode("Dark"); ctk.set_default_color_theme("blue")
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Steam Machine LED V74")
        self.geometry("500x950")
        self.protocol("WM_DELETE_WINDOW", self.esconder_janela)
        self.tabview = ctk.CTkTabview(self); self.tabview.pack(fill="both", expand=True, padx=10, pady=10)
        self.tab_geral = self.tabview.add("Geral"); self.tab_cores = self.tabview.add("Cores"); self.tab_monitor = self.tabview.add("Monitoramento")

        self.lbl_status_top = ctk.CTkLabel(self.tab_geral, text="STATUS: INICIANDO...", font=("Consolas", 24, "bold"), text_color="#00FF00")
        self.lbl_status_top.pack(pady=15)

        ctk.CTkLabel(self.tab_geral, text="Brilho").pack(pady=(5,0))
        self.slider_brilho = ctk.CTkSlider(self.tab_geral, from_=0, to=1, command=self.mudar_brilho); self.slider_brilho.set(estado["brilho"]); self.slider_brilho.pack(pady=5)
        self.log_box = ctk.CTkTextbox(self.tab_geral, height=150, font=("Consolas", 10)); self.log_box.pack(fill="x", padx=10, pady=10); self.after(1000, self.atualizar_log_gui)
        ctk.CTkButton(self.tab_geral, text="Salvar Tudo", command=salvar_config, fg_color="#008800", height=40).pack(pady=20, side="bottom")

        ctk.CTkLabel(self.tab_cores, text="Paleta", font=("Roboto", 18)).pack(pady=10)
        self.criar_seletor_cor(self.tab_cores, "Steam", "cor_steam"); self.criar_seletor_cor(self.tab_cores, "Navegador", "cor_opera")
        self.criar_seletor_cor(self.tab_cores, "Sistema (Load)", "cor_cpu"); self.criar_seletor_cor(self.tab_cores, "Temperatura", "cor_temp")
        self.criar_seletor_cor(self.tab_cores, "Fundo", "cor_fundo"); self.criar_seletor_cor(self.tab_cores, "Sucesso", "cor_sucesso")

        ctk.CTkLabel(self.tab_monitor, text="Comportamento", font=("Roboto", 18)).pack(pady=10)
        self.sw_load = ctk.CTkSwitch(self.tab_monitor, text="Mostrar Status em Ocioso", command=lambda: self.toggle_bool("mostrar_load")); 
        if estado.get("mostrar_load", True): self.sw_load.select()
        self.sw_load.pack(pady=5, anchor="w", padx=20)
        self.sw_gpu = ctk.CTkSwitch(self.tab_monitor, text="Fonte: GPU (NVIDIA) vs CPU (LibreHW)", command=lambda: self.toggle_bool("monitorar_gpu"))
        if estado["monitorar_gpu"]: self.sw_gpu.select()
        self.sw_gpu.pack(pady=5, anchor="w", padx=20)
        ctk.CTkLabel(self.tab_monitor, text="Ciclo de Exibição", font=("Roboto", 14, "bold")).pack(pady=(15,5), anchor="w", padx=20)
        self.sw_carrossel = ctk.CTkSwitch(self.tab_monitor, text="Ativar Carrossel (Load <-> Temp)", command=lambda: self.toggle_bool("modo_carrossel"))
        if estado.get("modo_carrossel", False): self.sw_carrossel.select()
        self.sw_carrossel.pack(pady=5, anchor="w", padx=20)
        ctk.CTkLabel(self.tab_monitor, text="Tempo de Troca (s)").pack(pady=(5,0), anchor="w", padx=20)
        self.slider_tempo = ctk.CTkSlider(self.tab_monitor, from_=2, to=30, number_of_steps=28, command=self.mudar_tempo); self.slider_tempo.set(estado.get("tempo_carrossel", 5)); self.slider_tempo.pack(pady=5, anchor="w", padx=20)
        ctk.CTkLabel(self.tab_monitor, text="Hardware", font=("Roboto", 14, "bold")).pack(pady=(15,5), anchor="w", padx=20)
        self.sw_dir = ctk.CTkSwitch(self.tab_monitor, text="Inverter Direção", command=lambda: self.toggle_bool("inverter_direcao"))
        if estado["inverter_direcao"]: self.sw_dir.select(); self.sw_dir.pack(pady=5, anchor="w", padx=20)
        f_zona = ctk.CTkFrame(self.tab_monitor, fg_color="transparent"); f_zona.pack(pady=5, anchor="w", padx=20)
        ctk.CTkLabel(f_zona, text="Zona Index:").pack(side="left")
        self.entry_zona = ctk.CTkEntry(f_zona, width=30); self.entry_zona.insert(0, str(estado["zona_index"])); self.entry_zona.pack(side="left", padx=2)
        ctk.CTkLabel(f_zona, text=" | Pular LEDs:").pack(side="left", padx=(10, 2))
        self.entry_led_start = ctk.CTkEntry(f_zona, width=30); self.entry_led_start.insert(0, str(estado["led_inicial"])); self.entry_led_start.pack(side="left")
        ctk.CTkButton(f_zona, text="Set", width=40, command=self.mudar_zona).pack(side="left", padx=10)

    def atualizar_log_gui(self):
        if log_msg: txt = "\n".join(log_msg); self.log_box.delete("0.0", "end"); self.log_box.insert("0.0", txt)
        self.lbl_status_top.configure(text=f"STATUS: {status_texto_global}")
        self.after(500, self.atualizar_log_gui)
    
    def criar_seletor_cor(self, parent, texto, chave):
        frame = ctk.CTkFrame(parent, fg_color="transparent"); frame.pack(pady=2, fill="x", padx=20)
        ctk.CTkLabel(frame, text=texto).pack(side="left")
        btn = ctk.CTkButton(frame, text="", width=50, fg_color=estado[chave], command=lambda c=chave: self.escolher_cor(c))
        btn.pack(side="right")
        setattr(self, f"btn_{chave}", btn)

    def escolher_cor(self, chave):
        cor = tkinter.colorchooser.askcolor(color=estado[chave])[1]
        if cor:
            global modo_teste_cor, cor_teste_temp
            estado[chave] = cor; salvar_config()
            btn = getattr(self, f"btn_{chave}", None)
            if btn: btn.configure(fg_color=cor)
            cor_teste_temp = cor; modo_teste_cor = True; self.after(1000, self.fim_teste_cor)

    def fim_teste_cor(self): global modo_teste_cor; modo_teste_cor = False
    def mudar_brilho(self, valor): estado["brilho"] = valor
    def mudar_tempo(self, valor): estado["tempo_carrossel"] = int(valor)
    def toggle_bool(self, chave): estado[chave] = not estado[chave]; salvar_config()
    def mudar_zona(self):
        try: 
            val_z = int(self.entry_zona.get())
            val_s = int(self.entry_led_start.get())
            estado["zona_index"] = val_z
            estado["led_inicial"] = val_s
            salvar_config()
            log(f"Config Hardware: Zona {val_z}, Pular {val_s}")
        except: pass
    
    def esconder_janela(self):
        self.withdraw()
        if not hasattr(self, 'tray_icon'): self.criar_tray_icon()
        
    def criar_tray_icon(self):
        image = Image.new('RGB', (64, 64), color=(0, 0, 0))
        d = ImageDraw.Draw(image); d.ellipse([10, 10, 54, 54], outline=(0, 255, 0), width=3); d.ellipse([20, 20, 44, 44], fill=(0, 255, 0))
        menu = (pystray.MenuItem('Abrir Painel', self.mostrar_janela), pystray.MenuItem('Sair', self.sair_app))
        self.tray_icon = pystray.Icon("name", image, "Steam Machine LED", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()
    
    def mostrar_janela(self): self.deiconify(); self.tray_icon.stop(); del self.tray_icon
    def sair_app(self): global app_rodando; app_rodando = False; self.tray_icon.stop(); self.quit(); sys.exit()

if __name__ == "__main__":
    carregar_config()
    try:
        threading.Thread(target=iniciar_servidor_opera, daemon=True).start()
        threading.Thread(target=loop_principal_leds, daemon=True).start()
        app = App()
        app.esconder_janela()
        app.mainloop()
    except Exception as e:
        with open("crash_log.txt", "w") as f: f.write(str(e))
