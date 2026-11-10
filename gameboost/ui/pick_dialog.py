"""Диалоги: подтверждение и ввод текста."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMessageBox, QPushButton, QVBoxLayout)

from ..i18n import tr


def confirm(parent, title: str, text: str, yes_text: str, no_text: str) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Question)
    box.setText(text)
    yes = box.addButton(yes_text, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(no_text, QMessageBox.ButtonRole.RejectRole)
    box.exec()
    return box.clickedButton() == yes


def ask_text(parent, title: str, label: str, text: str = "") -> tuple[bool, str]:
    d = QInputDialog(parent)
    d.setWindowTitle(title)
    d.setLabelText(label)
    d.setTextValue(text)
    d.setOkButtonText(tr("OK"))
    d.setCancelButtonText(tr("Отмена"))
    ok = d.exec() == QDialog.DialogCode.Accepted
    return ok, d.textValue()
