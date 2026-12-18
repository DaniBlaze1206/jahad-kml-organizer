import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from kml_core import FarmerGroup, KmlVillageOrganizer, normalize_persian


def open_in_google_earth(file_path: Path):
    system = platform.system()
    if system == "Windows":
        os.startfile(str(file_path))
    elif system == "Darwin":
        subprocess.Popen(["open", str(file_path)])
    else:
        subprocess.Popen(["xdg-open", str(file_path)])


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("مرتب‌ساز الفبایی اراضی جهاد کشاورزی (KMZ)")
        self.resize(1100, 660)

        self.organizer: Optional[KmlVillageOrganizer] = None
        self.filtered_farmers: List[FarmerGroup] = []
        self.saved_output_path: Optional[Path] = None

        self._setup_ui()

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        # انتخاب فایل ورودی، ستون نام مالک و ترتیب نام
        top_bar = QHBoxLayout()
        self.btn_open = QPushButton("📂 انتخاب فایل KMZ / KML روستا")
        self.btn_open.setMinimumHeight(40)
        self.btn_open.clicked.connect(self.load_village_file)

        self.lbl_file = QLabel("هنوز فایلی انتخاب نشده است.")
        self.lbl_file.setStyleSheet("color: #555; font-weight: bold;")

        lbl_field = QLabel("ستون نام مالک:")
        self.combo_owner_field = QComboBox()
        self.combo_owner_field.setMinimumWidth(160)
        self.combo_owner_field.setMinimumHeight(34)
        self.combo_owner_field.addItem("تشخیص خودکار", None)
        self.combo_owner_field.setEnabled(False)
        self.combo_owner_field.currentIndexChanged.connect(self.on_options_changed)

        lbl_order = QLabel("ترتیب نام:")
        self.combo_name_order = QComboBox()
        self.combo_name_order.setMinimumWidth(160)
        self.combo_name_order.setMinimumHeight(34)
        self.combo_name_order.addItem("تشخیص خودکار", "auto")
        self.combo_name_order.addItem("نام خانوادگی + نام", "last_first")
        self.combo_name_order.addItem("نام + نام خانوادگی", "first_last")
        self.combo_name_order.setEnabled(False)
        self.combo_name_order.currentIndexChanged.connect(self.on_options_changed)

        top_bar.addWidget(self.btn_open)
        top_bar.addWidget(self.lbl_file, stretch=1)
        top_bar.addWidget(lbl_field)
        top_bar.addWidget(self.combo_owner_field)
        top_bar.addWidget(lbl_order)
        top_bar.addWidget(self.combo_name_order)
        layout.addLayout(top_bar)

        # جستجو و دکمه ذخیره خروجی مرتب‌شده
        action_bar = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("🔍 جستجو در پیش‌نمایش (نام، فامیلی، حرف یا کد)...")
        self.search_input.setMinimumHeight(36)
        self.search_input.textChanged.connect(self.apply_filter)

        self.btn_save = QPushButton("💾 مرتب‌سازی و ذخیره فایل خروجی")
        self.btn_save.setMinimumHeight(36)
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self.save_sorted_file)

        self.btn_launch = QPushButton("🌍 باز کردن خروجی در Google Earth")
        self.btn_launch.setMinimumHeight(36)
        self.btn_launch.setEnabled(False)
        self.btn_launch.clicked.connect(self.launch_google_earth)

        action_bar.addWidget(self.search_input, stretch=2)
        action_bar.addWidget(self.btn_save)
        action_bar.addWidget(self.btn_launch)
        layout.addLayout(action_bar)

        # جدول پیش‌نمایش (فقط‌خواندنی)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["ردیف", "پوشه حرف", "نام و نام خانوادگی", "فامیلی (مبنای مرتب‌سازی)", "کد قطعات / موارد"]
        )
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.table.setColumnWidth(2, 230)

        layout.addWidget(self.table)

        self.lbl_status = QLabel("آماده برای بارگذاری فایل KMZ روستا")
        layout.addWidget(self.lbl_status)

    def load_village_file(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "انتخاب فایل Google Earth روستا",
            "",
            "Google Earth Files (*.kmz *.kml);;All Files (*)",
        )
        if not file_path:
            return

        try:
            organizer = KmlVillageOrganizer(file_path)
        except Exception as exc:
            QMessageBox.critical(
                self,
                "خطا در خواندن فایل",
                f"امکان خواندن فایل وجود نداشت:\n{exc}",
            )
            return

        self.organizer = organizer
        self.saved_output_path = None
        self.btn_launch.setEnabled(False)

        self.lbl_file.setText(f"فایل فعال: {Path(file_path).name}")
        has_data = bool(organizer.farmers or organizer.unclassified_items)
        self.btn_save.setEnabled(has_data)

        self.combo_owner_field.blockSignals(True)
        self.combo_owner_field.clear()
        self.combo_owner_field.addItem("تشخیص خودکار", None)
        for field_name in organizer.detected_fields:
            self.combo_owner_field.addItem(field_name, field_name)
        self.combo_owner_field.setCurrentIndex(0)
        self.combo_owner_field.setEnabled(len(organizer.detected_fields) > 0)
        self.combo_owner_field.blockSignals(False)

        self.combo_name_order.blockSignals(True)
        self.combo_name_order.setCurrentIndex(0)
        self.combo_name_order.setEnabled(has_data)
        self.combo_name_order.blockSignals(False)

        self.search_input.clear()
        self.apply_filter()

    def on_options_changed(self):
        if not self.organizer:
            return
        selected_field = self.combo_owner_field.currentData()
        selected_order = self.combo_name_order.currentData()
        self.organizer.reorganize(owner_field=selected_field, name_order=selected_order)
        self.saved_output_path = None
        self.btn_launch.setEnabled(False)
        self.apply_filter()

    def apply_filter(self):
        if not self.organizer:
            return

        query = normalize_persian(self.search_input.text()).lower()
        if not query:
            self.filtered_farmers = list(self.organizer.farmers)
        else:
            self.filtered_farmers = [
                f
                for f in self.organizer.farmers
                if query in normalize_persian(f.full_name).lower()
                or query in f.letter
                or query in normalize_persian(f.last_name).lower()
                or query in normalize_persian(f.item_names).lower()
            ]

        self._populate_table()
        order_label = (
            "نام خانوادگی + نام"
            if self.organizer.detected_name_order == "last_first"
            else "نام + نام خانوادگی"
        )
        folder_state = "یافت شد" if self.organizer.has_ownership_folder else "یافت نشد"
        extra = (
            f" | بدون نام مالک: {len(self.organizer.unclassified_items)} مورد"
            if self.organizer.unclassified_items
            else ""
        )
        self.lbl_status.setText(
            f"حد مالکیت: {folder_state} | ترتیب نام: {order_label} | "
            f"کشاورزان: {len(self.organizer.farmers)} | "
            f"پوشه‌های حرف: {self.organizer.letter_count} | "
            f"کل موارد: {self.organizer.total_items}{extra}"
        )

    def _populate_table(self):
        self.table.setRowCount(len(self.filtered_farmers))
        for idx, farmer in enumerate(self.filtered_farmers):
            self.table.setItem(idx, 0, QTableWidgetItem(str(idx + 1)))
            self.table.setItem(idx, 1, QTableWidgetItem(farmer.letter))
            self.table.setItem(idx, 2, QTableWidgetItem(farmer.full_name))
            self.table.setItem(idx, 3, QTableWidgetItem(farmer.last_name))
            self.table.setItem(
                idx,
                4,
                QTableWidgetItem(f"{len(farmer.items)} مورد ({farmer.item_names})"),
            )

    def save_sorted_file(self):
        if not self.organizer:
            return
        src = self.organizer.file_path
        default_name = f"{src.stem}_sorted{src.suffix}"
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            "ذخیره فایل KMZ مرتب‌شده",
            str(src.with_name(default_name)),
            "Google Earth KMZ (*.kmz);;Google Earth KML (*.kml)",
        )
        if not out_path:
            return

        try:
            saved = self.organizer.save_organized(Path(out_path))
            self.saved_output_path = saved
            self.btn_launch.setEnabled(True)
            QMessageBox.information(
                self,
                "مرتب‌سازی انجام شد",
                f"فایل خروجی با دسته‌بندی الفبایی با موفقیت ذخیره شد:\n{saved}",
            )
        except Exception as exc:
            QMessageBox.critical(
                self,
                "خطا در ذخیره فایل",
                f"خطا هنگام ذخیره فایل خروجی:\n{exc}",
            )

    def launch_google_earth(self):
        if not self.saved_output_path or not self.saved_output_path.exists():
            return
        try:
            open_in_google_earth(self.saved_output_path)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "خطا در اجرا",
                f"اجرای Google Earth با خطا مواجه شد:\n{exc}\n\n"
                "مطمئن شوید Google Earth Pro روی سیستم نصب است.",
            )


def main():
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.RightToLeft)
    app.setFont(QFont("Tahoma", 10))

    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()