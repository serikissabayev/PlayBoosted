"""Тема оформления в духе shadcn/ui (палитра Zinc, радиусы 6–12 px, тонкие границы, чёрная/белая primary-кнопка).

Сам shadcn/ui это React-библиотека, в Qt её не запустить, поэтому берём его дизайн-токены и повторяем в QSS.
Брендовые цвета режимов (зелёный игровой, бирюзовый тихий, янтарный лёгкий) остаются только как акценты статусов."""

PALETTES = {
    "light": dict(bg="#ffffff", panel="#ffffff", panel2="#fafafa", text="#09090b", sub="#71717a",
                  border="#e4e4e7", accent="#16a34a", accent_text="#ffffff", accent_soft="#f4f4f5",
                  quiet="#0d9488", quiet_soft="#f0fdfa", danger="#ef4444", hover="#f4f4f5",
                  input="#ffffff", log_bg="#fafafa", primary="#18181b", primary_fg="#fafafa", muted="#f4f4f5"),
    "dark": dict(bg="#09090b", panel="#09090b", panel2="#18181b", text="#fafafa", sub="#a1a1aa",
                 border="#27272a", accent="#22c55e", accent_text="#052e16", accent_soft="#27272a",
                 quiet="#2dd4bf", quiet_soft="#042f2e", danger="#f87171", hover="#27272a",
                 input="#09090b", log_bg="#18181b", primary="#fafafa", primary_fg="#18181b", muted="#27272a"),
}


# Приглушённые «светофорные» цвета для выбора игра / лёгкая / не игра (намеренно не кричащие)
TONES = {
    "light": dict(g=("rgba(86,140,78,40)", "#3f6b3c", "rgba(86,140,78,90)", "rgba(86,140,78,70)"),
                  y=("rgba(196,160,50,44)", "#745f20", "rgba(196,160,50,100)", "rgba(196,160,50,76)"),
                  r=("rgba(190,100,92,36)", "#86483f", "rgba(190,100,92,90)", "rgba(190,100,92,66)")),
    "dark": dict(g=("rgba(110,160,100,46)", "#a9d0a3", "rgba(110,160,100,90)", "rgba(110,160,100,95)"),
                 y=("rgba(205,175,80,46)", "#dcc982", "rgba(205,175,80,90)", "rgba(205,175,80,95)"),
                 r=("rgba(200,110,105,46)", "#dca7a2", "rgba(200,110,105,90)", "rgba(200,110,105,95)")),
}

GLASS = {
    "light": dict(bg="transparent", panel="rgba(255,255,255,105)", panel2="rgba(255,255,255,70)",
                  border="rgba(0,0,0,30)", hover="rgba(0,0,0,16)", muted="rgba(0,0,0,14)", input="rgba(255,255,255,140)",
                  log_bg="rgba(255,255,255,80)", side="transparent", popup="rgba(252,252,252,200)", text="#1a1a1a"),
    "dark": dict(bg="transparent", panel="rgba(255,255,255,12)", panel2="rgba(255,255,255,7)",
                 border="rgba(255,255,255,26)", hover="rgba(255,255,255,22)", muted="rgba(255,255,255,20)",
                 input="rgba(255,255,255,14)", log_bg="rgba(0,0,0,70)", side="transparent",
                 popup="rgba(44,44,44,200)", text="#ffffff"),
}


def stylesheet(name: str, check_png: str = "", glass: bool = False, solid_popup: bool = False) -> str:
    p = dict(PALETTES.get(name, PALETTES["light"]))
    t = TONES.get(name, TONES["light"])
    p["side"], p["popup"] = p["panel"], p["panel"]
    if glass:
        p.update(GLASS.get(name, GLASS["light"]))
        if solid_popup:        # у встроенного градиента выпадающие списки обычные окна, прозрачными им не быть
            p["popup"] = "#fcfcfc" if name == "light" else "#2b2b30"
    dlg = "#f3f3f5" if name == "light" else "#2b2b30"      # диалоги всегда сплошные, иначе белый текст на белом
    check = f"image: url({check_png.replace(chr(92), '/')});" if check_png else ""
    return f"""
* {{ font-family: 'Inter Variable', 'Inter', 'Segoe UI', 'Noto Sans', sans-serif; font-size: 13px; color: {p['text']}; }}
QMainWindow, QWidget#root, QWidget#page {{ background: {p['bg']}; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QDialog, QMessageBox, QInputDialog {{ background: {dlg}; }}
QMessageBox QLabel, QInputDialog QLabel {{ background: transparent; color: {p['text']}; }}
QToolTip {{ background: {p['primary']}; color: {p['primary_fg']}; border: none; border-radius: 6px; padding: 6px 10px; }}

#sidebar {{ background: {p['side']}; border-right: 1px solid {p['border']}; }}
#logo {{ font-size: 20px; font-weight: 600; letter-spacing: -0.3px; }}
#logoSub {{ color: {p['sub']}; font-size: 11px; letter-spacing: 3px; }}
QPushButton#nav {{ text-align: left; padding: 9px 12px; border: none; border-radius: 8px;
                  background: transparent; font-size: 14px; font-weight: 500; color: {p['sub']}; }}
QPushButton#nav:hover {{ background: {p['hover']}; color: {p['text']}; }}
QPushButton#nav:checked {{ background: {p['muted']}; color: {p['text']}; font-weight: 600; }}

QFrame#card, QFrame#panel {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 12px; }}
QFrame#statusCard {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 14px; }}
QFrame#miniCard {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 12px; }}
QFrame#sideStatus {{ background: {p['panel2']}; border: 1px solid {p['border']}; border-radius: 10px; }}
QFrame#card[off="true"] {{ background: {p['panel2']}; }}

QLabel#h1 {{ font-size: 24px; font-weight: 600; letter-spacing: -0.4px; }}
QLabel#h2 {{ font-size: 15px; font-weight: 600; letter-spacing: -0.2px; }}
QLabel#big {{ font-size: 26px; font-weight: 600; letter-spacing: -0.5px; }}
QLabel#sub {{ color: {p['sub']}; }}
QLabel#badge {{ background: {p['primary']}; color: {p['primary_fg']}; border-radius: 6px; padding: 2px 8px;
               font-size: 11px; font-weight: 600; }}
QLabel#badgeQuiet {{ background: {p['muted']}; color: {p['text']}; border: 1px solid {p['border']}; border-radius: 6px; padding: 2px 8px;
                    font-size: 11px; font-weight: 600; }}
QLabel#pillRun {{ color: {p['accent']}; font-weight: 600; font-size: 12px; }}
QLabel#warn {{ color: {p['danger']}; }}

QPushButton {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 8px 16px; font-weight: 500; }}
QPushButton:hover {{ background: {p['hover']}; }}
QPushButton:disabled {{ color: {p['sub']}; }}
QPushButton#primary {{ background: {p['primary']}; color: {p['primary_fg']}; border: none; font-weight: 500; }}
QPushButton#primary:hover {{ background: {p['primary']}; }}
QPushButton#primary:disabled {{ background: {p['muted']}; color: {p['sub']}; }}
QPushButton#seg, QPushButton#segQuiet {{ border-radius: 8px; padding: 8px 18px; background: {p['muted']}; border: none; color: {p['sub']}; }}
QPushButton#seg:checked, QPushButton#segQuiet:checked {{ background: {p['primary']}; color: {p['primary_fg']}; font-weight: 600; border: none; }}
QPushButton#seg[blink="true"] {{ background: rgba(110,160,100,170); color: #ffffff; border: 1px solid rgba(140,200,128,230); }}
QFrame#termScreen {{ background: #09090b; border-radius: 12px; border: 1px solid #27272a; }}
QLabel#termText {{ background: transparent; color: #e4e4e7; font-family: 'Cascadia Mono', 'Consolas', 'DejaVu Sans Mono', monospace; font-size: 13px; }}
QFrame#runRow {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 10px; }}
QPushButton#actGame, QPushButton#actLight, QPushButton#actIgnore {{ padding: 6px 13px; border-radius: 8px; font-weight: 500; }}
QPushButton#actGame {{ background: {t['g'][0]}; color: {t['g'][1]}; border: 1px solid {t['g'][2]}; }}
QPushButton#actGame:hover {{ background: {t['g'][3]}; }}
QPushButton#actLight {{ background: {t['y'][0]}; color: {t['y'][1]}; border: 1px solid {t['y'][2]}; }}
QPushButton#actLight:hover {{ background: {t['y'][3]}; }}
QPushButton#actIgnore {{ background: {t['r'][0]}; color: {t['r'][1]}; border: 1px solid {t['r'][2]}; }}
QPushButton#actIgnore:hover {{ background: {t['r'][3]}; }}
QPushButton#actReset {{ padding: 6px 13px; border-radius: 8px; color: {p['sub']}; }}
QLabel#badgeGame {{ background: {t['g'][3]}; color: {t['g'][1]}; border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600; }}
QLabel#badgeLight {{ background: {t['y'][3]}; color: {t['y'][1]}; border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600; }}
QLabel#badgeIgnore {{ background: {t['r'][3]}; color: {t['r'][1]}; border-radius: 6px; padding: 2px 8px; font-size: 11px; font-weight: 600; }}
QPushButton#icon {{ border-radius: 8px; padding: 0; min-width: 40px; max-width: 40px; min-height: 40px; max-height: 40px; font-size: 16px; }}
QToolButton {{ border: none; border-radius: 6px; padding: 4px 8px; font-size: 13px; color: {p['sub']}; }}
QToolButton:hover {{ background: {p['hover']}; }}
QToolButton::menu-indicator {{ image: none; }}

QSpinBox, QDoubleSpinBox {{ min-height: 20px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0px; border: none; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background: {p['input']}; border: 1px solid {p['border']};
        border-radius: 8px; padding: 8px 10px; selection-background-color: {p['muted']}; selection-color: {p['text']}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {p['primary']}; }}
QAbstractSpinBox QLineEdit, QComboBox QLineEdit {{ background: transparent; border: none; padding: 0 0 0 6px; margin: 0; }}
QComboBoxPrivateContainer {{ background: transparent; border: none; }}
QComboBox QAbstractItemView {{ background: {p['popup']}; border: 1px solid {p['border']}; selection-background-color: {p['muted']};
        selection-color: {p['text']}; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {p['border']}; background: {p['input']}; }}
QCheckBox::indicator:checked {{ background: {p['accent']}; border: 1px solid {p['accent']}; {check} }}
QListWidget {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 10px; padding: 6px; }}
QListWidget::item {{ padding: 7px 8px; border-radius: 6px; }}
QListWidget::item:selected {{ background: {p['muted']}; color: {p['text']}; }}
QPlainTextEdit {{ background: {p['log_bg']}; border: 1px solid {p['border']}; border-radius: 10px; padding: 8px;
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
