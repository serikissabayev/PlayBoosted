"""Pro-grade Obsidian & Emerald / Slate & Emerald design system for PlayBoosted."""

PALETTES = {
    "light": dict(
        bg="#f4f6fa", panel="#ffffff", panel2="#eef2f7", text="#0f172a", sub="#64748b",
        border="#e2e8f0", accent="#059669", accent_text="#ffffff", accent_soft="#ecfdf5",
        quiet="#0891b2", quiet_soft="#ecfeff", danger="#e11d48", hover="#f1f5f9",
        input="#ffffff", log_bg="#f8fafc", primary="#059669", primary_fg="#ffffff", muted="#e2e8f0",
    ),
    "dark": dict(
        bg="#0b0e14", panel="#111622", panel2="#161c2c", text="#f1f5f9", sub="#94a3b8",
        border="#1e293b", accent="#10b981", accent_text="#022c22", accent_soft="#064e3b",
        quiet="#06b6d4", quiet_soft="#083344", danger="#f43f5e", hover="#1e293b",
        input="#0f141f", log_bg="#090c12", primary="#10b981", primary_fg="#022c22", muted="#1e293b",
    ),
}


# Crisp, modern status tones for Game / Ignore pills
TONES = {
    "light": dict(
        g=("rgba(5,150,105,22)", "#047857", "rgba(5,150,105,85)", "rgba(5,150,105,40)"),
        r=("rgba(225,29,72,20)", "#be123c", "rgba(225,29,72,80)", "rgba(225,29,72,36)"),
    ),
    "dark": dict(
        g=("rgba(16,185,129,28)", "#34d399", "rgba(16,185,129,95)", "rgba(16,185,129,50)"),
        r=("rgba(244,63,94,28)", "#fb7185", "rgba(244,63,94,95)", "rgba(244,63,94,50)"),
    ),
}

GLASS = {
    "light": dict(
        bg="transparent", panel="rgba(255,255,255,155)", panel2="rgba(248,250,252,115)",
        border="rgba(15,23,42,24)", hover="rgba(15,23,42,14)", muted="rgba(15,23,42,16)",
        input="rgba(255,255,255,180)", log_bg="rgba(248,250,252,130)", side="rgba(255,255,255,90)",
        popup="rgba(255,255,255,235)", text="#0f172a",
    ),
    "dark": dict(
        bg="transparent", panel="rgba(17,22,34,175)", panel2="rgba(22,28,44,140)",
        border="rgba(148,163,184,34)", hover="rgba(148,163,184,26)", muted="rgba(148,163,184,28)",
        input="rgba(15,20,31,180)", log_bg="rgba(9,12,18,160)", side="rgba(11,14,20,130)",
        popup="rgba(17,22,34,240)", text="#f1f5f9",
    ),
}


def stylesheet(name: str, check_png: str = "", glass: bool = False, solid_popup: bool = False,
               arrows: tuple[str, str] = ("", "")) -> str:
    p = dict(PALETTES.get(name, PALETTES["light"]))
    t = TONES.get(name, TONES["light"])
    p["side"], p["popup"] = p["panel"], p["panel"]
    if glass:
        p.update(GLASS.get(name, GLASS["light"]))
        if solid_popup:        # у встроенного градиента выпадающие списки обычные окна, прозрачными им не быть
            p["popup"] = "#fcfcfc" if name == "light" else "#2b2b30"
    tipb = "#b6bcc8" if name == "light" else "#565b68"     # рамка подсказки: заметная на любом фоне
    dlg = "#f3f3f5" if name == "light" else "#2b2b30"      # диалоги всегда сплошные, иначе белый текст на белом
    check = f"image: url({check_png.replace(chr(92), '/')});" if check_png else ""
    up, down = (f"image: url({a.replace(chr(92), '/')});" if a else "" for a in arrows)
    if name == "light":
        card_top = "rgba(255,255,255,220)" if glass else "#ffffff"
        card_bot = "rgba(241,245,249,185)" if glass else "#f4f7fb"
        b_top = "rgba(255,255,255,250)"
        b_side = "rgba(15,23,42,18)"
        b_bot = "rgba(15,23,42,38)"
    else:
        card_top = "rgba(26,34,52,200)" if glass else "#161d2e"
        card_bot = "rgba(13,18,29,195)" if glass else "#0e131f"
        b_top = "rgba(255,255,255,42)"
        b_side = "rgba(148,163,184,28)"
        b_bot = "rgba(0,0,0,145)"
    card_bg = f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {card_top}, stop:1 {card_bot})"
    card_border = f"border-top: 1px solid {b_top}; border-left: 1px solid {b_side}; border-right: 1px solid {b_side}; border-bottom: 2px solid {b_bot};"
    return f"""
* {{ font-family: 'Inter Variable', 'Inter', 'Segoe UI', 'Noto Sans', sans-serif; font-size: 13px; color: {p['text']}; }}
QMainWindow, QWidget#root, QWidget#page {{ background: {p['bg']}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QDialog, QMessageBox, QInputDialog {{ background: {dlg}; }}
QMessageBox QLabel, QInputDialog QLabel {{ background: transparent; color: {p['text']}; }}
QToolTip {{ background: {dlg}; color: {p['text']}; border: 1px solid {tipb}; border-radius: 10px; padding: 7px 12px; font-size: 12.5px; }}

#sidebar {{ background: {p['side']}; border-right: 1px solid {p['border']}; }}
#logo {{ font-size: 20px; font-weight: 700; letter-spacing: -0.4px; color: {p['text']}; }}
#logoSub {{ color: {p['accent']}; font-size: 10px; font-weight: 700; letter-spacing: 3.2px; }}
QPushButton#nav {{ text-align: left; padding: 10px 14px; border: 1px solid transparent; border-radius: 10px;
                  background: transparent; font-size: 13.5px; font-weight: 500; color: {p['sub']}; }}
QPushButton#nav:hover {{ background: {p['hover']}; color: {p['text']}; }}
QPushButton#nav:checked {{ background: {p['accent_soft']}; color: {p['accent']}; border: 1px solid {p['border']}; font-weight: 600; }}

QFrame#card, QFrame#panel {{ background: {card_bg}; {card_border} border-radius: 14px; }}
QFrame#statusCard {{ background: {card_bg}; {card_border} border-radius: 18px; }}
QFrame#miniCard {{ background: {card_bg}; {card_border} border-radius: 13px; }}
QFrame#sideStatus {{ background: {card_bg}; {card_border} border-radius: 12px; }}
QFrame#card[off="true"] {{ background: {p['panel2']}; border: 1px solid {b_side}; opacity: 0.85; }}

QLabel#h1 {{ font-size: 24px; font-weight: 700; letter-spacing: -0.5px; }}
QLabel#h2 {{ font-size: 15px; font-weight: 600; letter-spacing: -0.2px; }}
QLabel#big {{ font-size: 26px; font-weight: 700; letter-spacing: -0.6px; }}
QLabel#sub {{ color: {p['sub']}; }}
QLabel#badge {{ background: {p['accent_soft']}; color: {p['accent']}; border: 1px solid {p['accent']}; border-radius: 6px; padding: 2px 8px;
               font-size: 11px; font-weight: 600; }}
QLabel#pillRun {{ color: {p['accent']}; font-weight: 600; font-size: 12px; }}
QLabel#warn {{ color: {p['danger']}; }}

QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p['panel2']}, stop:1 {p['panel']});
    border-top: 1px solid {p['border']}; border-left: 1px solid {p['border']};
    border-right: 1px solid {p['border']}; border-bottom: 2px solid {p['border']};
    border-radius: 9px; padding: 8px 16px; font-weight: 600;
}}
QPushButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p['hover']}, stop:1 {p['panel2']});
    border-bottom: 2px solid {p['sub']};
}}
QPushButton:pressed, QPushButton:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p['panel']}, stop:1 {p['panel2']});
    border-top: 2px solid {p['border']}; border-bottom: 1px solid {p['border']};
    padding: 9px 16px 7px 16px;
}}
QPushButton:disabled {{ color: {p['sub']}; background: {p['panel2']}; border-bottom: 1px solid {p['border']}; }}

QPushButton#primary {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #34d399, stop:0.15 {p['primary']}, stop:1 #059669);
    color: {p['primary_fg']};
    border-top: 1px solid #6ee7b7; border-left: 1px solid #10b981;
    border-right: 1px solid #059669; border-bottom: 3px solid #047857;
    font-weight: 700;
}}
QPushButton#primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #6ee7b7, stop:0.15 #34d399, stop:1 #10b981);
    border-bottom: 3px solid #065f46;
}}
QPushButton#primary:pressed, QPushButton#primary:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #047857, stop:1 #059669);
    border-top: 3px solid #064e3b; border-left: 1px solid #047857;
    border-right: 1px solid #047857; border-bottom: 1px solid #065f46;
    padding: 10px 16px 6px 16px;
}}
QPushButton#primary:disabled {{
    background: {p['muted']}; color: {p['sub']};
    border: 1px solid {p['border']}; border-bottom: 1px solid {p['border']};
}}

QPushButton#seg, QPushButton#segQuiet, QPushButton#segBalanced {{
    border-radius: 9px; padding: 8px 14px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {p['panel2']}, stop:1 {p['muted']});
    border-top: 1px solid {p['border']}; border-left: 1px solid {p['border']};
    border-right: 1px solid {p['border']}; border-bottom: 3px solid {p['border']};
    color: {p['sub']}; font-weight: 500;
}}
QPushButton#seg:hover, QPushButton#segQuiet:hover, QPushButton#segBalanced:hover {{ color: {p['text']}; }}
QPushButton#seg:pressed, QPushButton#segQuiet:pressed, QPushButton#segBalanced:pressed {{
    padding: 10px 14px 6px 14px;
    border-top: 3px solid {p['border']}; border-bottom: 1px solid {p['border']};
}}
QPushButton#seg:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #047857, stop:1 #059669);
    color: #ffffff; font-weight: 700;
    border-top: 3px solid #064e3b; border-left: 1px solid #047857;
    border-right: 1px solid #047857; border-bottom: 1px solid #10b981;
    padding: 10px 14px 6px 14px;
}}
QPushButton#segBalanced:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #b45309, stop:1 #d97706);
    color: #ffffff; font-weight: 700;
    border-top: 3px solid #78350f; border-left: 1px solid #b45309;
    border-right: 1px solid #b45309; border-bottom: 1px solid #f59e0b;
    padding: 10px 14px 6px 14px;
}}
QPushButton#segQuiet:checked {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #0e7490, stop:1 #0891b2);
    color: #ffffff; font-weight: 700;
    border-top: 3px solid #164e63; border-left: 1px solid #0e7490;
    border-right: 1px solid #0e7490; border-bottom: 1px solid #22d3ee;
    padding: 10px 14px 6px 14px;
}}
QPushButton#seg[blink="true"] {{ background: rgba(16,185,129,210); color: #ffffff; border: 1px solid #6ee7b7; border-bottom: 3px solid #047857; }}

QFrame#termScreen {{ background: #090c12; border-radius: 12px; border: 1px solid #1e293b; }}
QLabel#termText {{ background: transparent; color: #e2e8f0; font-family: 'Cascadia Mono', 'Consolas', 'DejaVu Sans Mono', monospace; font-size: 13px; }}
QFrame#runRow {{ background: {card_bg}; {card_border} border-radius: 11px; }}
QPushButton#actGame, QPushButton#actIgnore {{ padding: 6px 13px; border-radius: 8px; font-weight: 600; }}
QPushButton#actGame {{ background: {t['g'][0]}; color: {t['g'][1]}; border: 1px solid {t['g'][2]}; border-bottom: 2px solid {t['g'][2]}; }}
QPushButton#actGame:hover {{ background: {t['g'][3]}; }}
QPushButton#actGame:pressed, QPushButton#actGame:checked {{ background: {t['g'][3]}; border-top: 2px solid {t['g'][2]}; border-bottom: 1px solid {t['g'][2]}; padding: 7px 13px 5px 13px; }}
QPushButton#actIgnore {{ background: {t['r'][0]}; color: {t['r'][1]}; border: 1px solid {t['r'][2]}; border-bottom: 2px solid {t['r'][2]}; }}
QPushButton#actIgnore:hover {{ background: {t['r'][3]}; }}
QPushButton#actIgnore:pressed, QPushButton#actIgnore:checked {{ background: {t['r'][3]}; border-top: 2px solid {t['r'][2]}; border-bottom: 1px solid {t['r'][2]}; padding: 7px 13px 5px 13px; }}
QPushButton#actReset {{ padding: 6px 13px; border-radius: 8px; color: {p['sub']}; }}
QLabel#badgeGame {{ background: {t['g'][3]}; color: {t['g'][1]}; border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600; }}
QLabel#badgeIgnore {{ background: {t['r'][3]}; color: {t['r'][1]}; border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600; }}
QPushButton#icon {{ border-radius: 9px; padding: 0; min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px; font-size: 16px; }}
QPushButton#icon:pressed, QPushButton#icon:checked {{ padding: 2px 0 0 0; border-top: 2px solid {p['border']}; border-bottom: 1px solid {p['border']}; }}
QToolButton {{ border: none; border-radius: 6px; padding: 4px 8px; font-size: 13px; color: {p['sub']}; }}
QToolButton:hover {{ background: {p['hover']}; }}
QToolButton::menu-indicator {{ image: none; }}

QSpinBox, QDoubleSpinBox {{ min-height: 22px; padding: 8px 14px; qproperty-alignment: AlignCenter; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0px; border: none; }}
QSpinBox#cpuSpin {{ padding: 8px 32px 8px 14px; }}
QSpinBox#cpuSpin::up-button, QSpinBox#cpuSpin::down-button {{ subcontrol-origin: border; width: 28px;
        border-left: 1px solid {p['border']}; background: {p['panel2']}; }}
QSpinBox#cpuSpin::up-button {{ subcontrol-position: top right; border-top-right-radius: 8px; border-bottom: 1px solid {p['border']}; }}
QSpinBox#cpuSpin::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 8px; }}
QSpinBox#cpuSpin::up-button:hover, QSpinBox#cpuSpin::down-button:hover {{ background: {p['muted']}; }}
QSpinBox#cpuSpin::up-button:pressed, QSpinBox#cpuSpin::down-button:pressed {{ background: {p['border']}; }}
QSpinBox#cpuSpin::up-arrow {{ width: 12px; height: 12px; {up} }}
QSpinBox#cpuSpin::down-arrow {{ width: 12px; height: 12px; {down} }}
QLineEdit, QComboBox {{ background: {p['input']}; border: 1px solid {p['border']};
        border-radius: 9px; padding: 8px 14px; selection-background-color: {p['muted']}; selection-color: {p['text']}; }}
QSpinBox, QDoubleSpinBox {{ background: {p['input']}; border: 1px solid {p['border']};
        border-radius: 9px; qproperty-alignment: AlignCenter; selection-background-color: {p['muted']}; selection-color: {p['text']}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {p['primary']}; }}
QAbstractSpinBox QLineEdit, QComboBox QLineEdit {{ background: transparent; border: none; padding: 0 6px 0 10px; margin: 0; }}
QComboBoxPrivateContainer {{ background: transparent; border: none; }}
QComboBox QAbstractItemView {{ background: {p['popup']}; border: 1px solid {p['border']}; selection-background-color: {p['muted']};
        selection-color: {p['text']}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {p['border']}; background: {p['input']}; }}
QCheckBox::indicator:checked {{ background: {p['accent']}; border: 1px solid {p['accent']}; {check} }}
QListWidget {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 10px; padding: 8px; }}
QListWidget::item {{ padding: 8px 12px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {p['muted']}; color: {p['text']}; }}
QPlainTextEdit {{ background: {card_bg}; {card_border} border-radius: 12px; padding: 12px 14px;
        font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 12px; }}
QMenu {{ background: {p['popup']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 7px 20px; border-radius: 4px; }}
QMenu::item:selected {{ background: {p['muted']}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['border']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QProgressBar {{ background: {p['border']}; border: none; border-radius: 3px; max-height: 6px; }}
QProgressBar::chunk {{ background: {p['primary']}; border-radius: 3px; }}
"""
