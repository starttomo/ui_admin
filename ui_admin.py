import sys
import math
import datetime
import logging
import numpy as np
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QTextEdit, QPushButton, QMessageBox, QFrame,
                             QStackedWidget, QLineEdit, QComboBox, QFileDialog,
                             QFormLayout, QDateTimeEdit)
from PyQt5.QtCore import Qt, pyqtSignal, QDateTime
from PyQt5.QtGui import QImage, QPixmap, QFont
import mysql.connector
import cv2
from animation_window import AnimationWindow
from billing_rules import BillingRulesPage
import os
import socket
import traceback
import json
import threading
import pandas as pd
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
from reportlab.lib import colors
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
os.environ['CUDA_VISIBLE_DEVICES'] = '-1'
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')

db_config = {
    'host': 'localhost',
    'user': 'root',
    'password': 'zhang728',
    'database': 'ry'
}

class ServerThread(threading.Thread):
    def __init__(self, parent):
        super().__init__()
        self.parent = parent
        self.running = True
        self.server_socket = None

    def run(self):
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_socket.bind(('127.0.0.1', 12345))
        self.server_socket.listen(5)
        self.server_socket.settimeout(1)
        logging.debug("TCP服务器启动，监听端口12345")
        while self.running:
            try:
                client_socket = None
                try:
                    client_socket, addr = self.server_socket.accept()
                except socket.timeout:
                    continue
                if client_socket:
                    buffer = b""
                    while True:
                        data = client_socket.recv(4096)
                        if not data:
                            break
                        buffer += data
                        while b"\n" in buffer:
                            msg_bytes, buffer = buffer.split(b"\n", 1)
                            try:
                                received_data = json.loads(msg_bytes.decode('utf-8'))
                                msg_type = received_data.get('type')
                                if msg_type == 'new_plate':
                                    plate_info = received_data.get('data')
                                    self.parent.update_ui_signal.emit(plate_info)
                                elif msg_type == 'payment_confirmed':
                                    self.parent.update_payment_signal.emit(received_data.get('plate'))
                            except Exception as e:
                                logging.error(f"解析TCP消息错误: {str(e)}")
                    client_socket.close()
            except Exception as e:
                logging.error(f"服务器错误: {str(e)}")
        try:
            self.server_socket.close()
        except Exception:
            pass
        logging.debug("TCP服务器停止")

    def stop(self):
        self.running = False
        try:
            dummy = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            dummy.connect(('127.0.0.1', 12345))
            dummy.close()
        except Exception:
            pass

class ReportPage(QWidget):
    def __init__(self):
        super().__init__()
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        title_label = QLabel("报表系统")
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setFont(QFont("Arial", 16, QFont.Bold))
        layout.addWidget(title_label)

        form_layout = QFormLayout()
        self.start_time_edit = QDateTimeEdit()
        self.start_time_edit.setCalendarPopup(True)
        self.start_time_edit.setDateTime(QDateTime.currentDateTime().addDays(-7))  # 默认一周前
        form_layout.addRow("开始时间:", self.start_time_edit)

        self.end_time_edit = QDateTimeEdit()
        self.end_time_edit.setCalendarPopup(True)
        self.end_time_edit.setDateTime(QDateTime.currentDateTime())
        form_layout.addRow("结束时间:", self.end_time_edit)

        self.plate_number_edit = QLineEdit()
        self.plate_number_edit.setPlaceholderText("输入车牌号（可选）")
        form_layout.addRow("车牌号:", self.plate_number_edit)

        layout.addLayout(form_layout)

        btn_layout = QHBoxLayout()
        export_excel_btn = QPushButton("导出Excel报表")
        export_excel_btn.clicked.connect(self.export_excel_report)
        export_pdf_btn = QPushButton("导出PDF报表")
        export_pdf_btn.clicked.connect(self.export_pdf_report)
        btn_layout.addWidget(export_excel_btn)
        btn_layout.addWidget(export_pdf_btn)
        layout.addLayout(btn_layout)

        self.result_text = QTextEdit()
        self.result_text.setReadOnly(True)
        self.result_text.setFixedHeight(300)
        layout.addWidget(QLabel("报表预览:"))
        layout.addWidget(self.result_text)

        layout.addStretch()

    def export_excel_report(self):
        file_path, _ = QFileDialog.getSaveFileName(self, "保存Excel报表", "停车场报表.xlsx", "Excel Files (*.xlsx)")
        if not file_path:
            return
        if not file_path.endswith('.xlsx'):
            file_path += '.xlsx'

        try:
            start_time = self.start_time_edit.dateTime().toPyDateTime()
            end_time = self.end_time_edit.dateTime().toPyDateTime()
            plate_number = self.plate_number_edit.text().strip()

            if end_time <= start_time:
                QMessageBox.critical(self, "错误", "结束时间必须晚于开始时间")
                return

            conn = mysql.connector.connect(**db_config)
            cursor = conn.cursor(dictionary=True)
            query = """
                SELECT
                    lp.plate_number AS 车牌号,
                    lp.plate_color AS 车牌颜色,
                    pr.status AS 停车状态,
                    ps.space_number AS 停车车位号,
                    pr.entry_time AS 进场时间,
                    pr.exit_time AS 出场时间,
                    pf.total_amount AS 费用,
                    pf.payment_status AS 支付状态
                FROM parking_records pr
                LEFT JOIN license_plates lp ON pr.plate_id = lp.plate_id
                LEFT JOIN parking_spaces ps ON pr.space_id = ps.space_id
                LEFT JOIN parking_fees pf ON pr.record_id = pf.record_id
                WHERE pr.entry_time >= %s AND pr.entry_time <= %s
            """
            params = [start_time, end_time]
            if plate_number:
                query += " AND lp.plate_number = %s"
                params.append(plate_number)
            query += " ORDER BY pr.entry_time DESC"

            cursor.execute(query, params)
            rows = cursor.fetchall()
            if not rows:
                QMessageBox.warning(self, "警告", "未找到符合条件的记录")
                self.result_text.setText("未找到符合条件的记录")
                return

            df = pd.DataFrame(rows)
            df.to_excel(file_path, index=False)
            self.result_text.setText(df.to_string(index=False))
            QMessageBox.information(self, "导出成功", f"Excel报表已保存到: {file_path}")
        except Exception as e:
            logging.error(f"导出Excel报表错误: {e}\n{traceback.format_exc()}")
            QMessageBox.critical(self, "导出失败", f"导出Excel报表失败: {e}")
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    def export_pdf_report(self):
        pdf_path, _ = QFileDialog.getSaveFileName(self, "保存PDF报表", "停车场报表.pdf", "PDF Files (*.pdf)")
        if not pdf_path:
            return
        if not pdf_path.endswith('.pdf'):
            pdf_path += '.pdf'

        try:
            start_time = self.start_time_edit.dateTime().toPyDateTime()
            end_time = self.end_time_edit.dateTime().toPyDateTime()
            plate_number = self.plate_number_edit.text().strip()

            if end_time <= start_time:
                QMessageBox.critical(self, "错误", "结束时间必须晚于开始时间")
                return

            font_path = os.path.abspath("SimHei.ttf")
            pdfmetrics.registerFont(TTFont("SimHei", font_path))

            conn = mysql.connector.connect(**db_config)
            cursor = conn.cursor(dictionary=True)
            query = """
                SELECT
                    lp.plate_number AS 车牌号,
                    lp.plate_color AS 车牌颜色,
                    pr.status AS 停车状态,
                    ps.space_number AS 停车车位号,
                    pr.entry_time AS 进场时间,
                    pr.exit_time AS 出场时间,
                    pf.total_amount AS 费用,
                    pf.payment_status AS 支付状态
                FROM parking_records pr
                LEFT JOIN license_plates lp ON pr.plate_id = lp.plate_id
                LEFT JOIN parking_spaces ps ON pr.space_id = ps.space_id
                LEFT JOIN parking_fees pf ON pr.record_id = pf.record_id
                WHERE pr.entry_time >= %s AND pr.entry_time <= %s
            """
            params = [start_time, end_time]
            if plate_number:
                query += " AND lp.plate_number = %s"
                params.append(plate_number)
            query += " ORDER BY pr.entry_time DESC"

            cursor.execute(query, params)
            rows = cursor.fetchall()
            if not rows:
                QMessageBox.warning(self, "警告", "未找到符合条件的记录")
                self.result_text.setText("未找到符合条件的记录")
                return

            df = pd.DataFrame(rows)
            self.result_text.setText(df.to_string(index=False))

            data = [df.columns.tolist()] + df.values.tolist()
            doc = SimpleDocTemplate(pdf_path, pagesize=A4)
            table = Table(data, repeatRows=1)
            table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'SimHei'),
                ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('ROWHEIGHT', (0, 0), (-1, -1), 12)
            ]))
            doc.build([table])
            QMessageBox.information(self, "导出成功", f"PDF报表已保存到: {pdf_path}")
        except Exception as e:
            logging.error(f"导出PDF报表错误: {e}\n{traceback.format_exc()}")
            QMessageBox.critical(self, "导出失败", f"导出PDF报表失败: {e}")
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

class LicensePlateRecognizer(QMainWindow):
    update_ui_signal = pyqtSignal(dict)
    update_payment_signal = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("停车场管理员界面")
        self.setGeometry(100, 100, 1400, 800)
        self.image_path = None
        self.current_pixmap = None
        self.animation_window = None
        self.current_plate_number = None
        self.current_plate_color = None
        self.current_direction = None
        self.current_space_id = None
        self.stacked_widget = None
        self.server_thread = ServerThread(self)
        self.update_ui_signal.connect(self.handle_user_image)
        self.update_payment_signal.connect(self.handle_payment_confirmed)
        self.init_ui()
        self.server_thread.start()

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        main_layout = QHBoxLayout(central_widget)
        main_layout.setSpacing(10)
        main_layout.setContentsMargins(10, 10, 10, 10)
        self.setup_sidebar(main_layout)
        content_frame = QFrame()
        content_layout = QVBoxLayout(content_frame)
        self.stacked_widget = QStackedWidget()
        content_layout.addWidget(self.stacked_widget)
        self.plate_recognition_page = self.create_plate_recognition_page()
        self.stacked_widget.addWidget(self.plate_recognition_page)
        self.billing_rules_page = BillingRulesPage()
        self.stacked_widget.addWidget(self.billing_rules_page)
        self.report_page = ReportPage()
        self.stacked_widget.addWidget(self.report_page)
        main_layout.addWidget(content_frame)

    def setup_sidebar(self, main_layout):
        sidebar_frame = QFrame()
        sidebar_frame.setFixedWidth(200)
        sidebar_frame.setStyleSheet("background-color: #f0f0f0; border: 1px solid #ccc;")
        sidebar_layout = QVBoxLayout(sidebar_frame)
        sidebar_layout.setSpacing(5)
        sidebar_layout.setContentsMargins(5, 20, 5, 20)
        title_label = QLabel("停车场管理系统")
        title_label.setAlignment(Qt.AlignCenter)
        title_label.setFont(QFont("Arial", 12, QFont.Bold))
        sidebar_layout.addWidget(title_label)
        sidebar_layout.addSpacing(20)
        self.plate_recognition_btn = QPushButton("车牌识别")
        self.plate_recognition_btn.setMinimumHeight(40)
        self.plate_recognition_btn.clicked.connect(lambda: self.switch_page(0))
        sidebar_layout.addWidget(self.plate_recognition_btn)
        self.animation_btn = QPushButton("动画演示")
        self.animation_btn.setMinimumHeight(40)
        self.animation_btn.clicked.connect(self.show_animation_window)
        sidebar_layout.addWidget(self.animation_btn)
        self.billing_rules_btn = QPushButton("计费规则")
        self.billing_rules_btn.setMinimumHeight(40)
        self.billing_rules_btn.clicked.connect(lambda: self.switch_page(1))
        sidebar_layout.addWidget(self.billing_rules_btn)
        self.report_btn = QPushButton("报表系统")
        self.report_btn.setMinimumHeight(40)
        self.report_btn.clicked.connect(lambda: self.switch_page(2))
        sidebar_layout.addWidget(self.report_btn)
        sidebar_layout.addStretch()
        exit_btn = QPushButton("退出系统")
        exit_btn.setMinimumHeight(40)
        exit_btn.setStyleSheet("background-color: #ff6b6b; color: white;")
        exit_btn.clicked.connect(self.close)
        sidebar_layout.addWidget(exit_btn)
        main_layout.addWidget(sidebar_frame)

    def create_plate_recognition_page(self):
        page = QWidget()
        layout = QHBoxLayout(page)
        left_frame = QFrame()
        left_layout = QVBoxLayout(left_frame)
        self.image_label = QLabel("等待用户端上传车辆图像")
        self.image_label.setAlignment(Qt.AlignCenter)
        self.image_label.setStyleSheet("border: 1px solid gray; background-color: white;")
        self.image_label.setMinimumSize(640, 480)
        left_layout.addWidget(self.image_label)
        layout.addWidget(left_frame)
        right_frame = QFrame()
        right_layout = QVBoxLayout(right_frame)
        self.result_text = QTextEdit()
        self.result_text.setReadOnly(True)
        self.result_text.setMinimumHeight(200)
        right_layout.addWidget(QLabel("识别结果:"))
        right_layout.addWidget(self.result_text)
        modify_frame = QFrame()
        modify_layout = QHBoxLayout(modify_frame)
        modify_layout.addWidget(QLabel("车牌号:"))
        self.plate_edit = QLineEdit()
        modify_layout.addWidget(self.plate_edit)
        modify_layout.addWidget(QLabel("车牌颜色:"))
        self.color_combo = QComboBox()
        self.color_combo.addItems(["蓝", "绿", "黄"])
        modify_layout.addWidget(self.color_combo)
        modify_layout.addWidget(QLabel("操作类型:"))
        self.action_type_combo = QComboBox()
        self.action_type_combo.addItems(["进场", "离场"])
        modify_layout.addWidget(self.action_type_combo)
        save_btn = QPushButton("保存修改")
        save_btn.clicked.connect(self.save_modified_plate)
        modify_layout.addWidget(save_btn)
        right_layout.addWidget(modify_frame)
        right_layout.addStretch()
        layout.addWidget(right_frame)
        return page

    def switch_page(self, index):
        self.stacked_widget.setCurrentIndex(index)

    def show_animation_window(self):
        if not self.animation_window:
            self.animation_window = AnimationWindow(self)
        self.animation_window.show()
        self.animation_window.raise_()
        self.animation_window.activateWindow()

    def handle_user_image(self, plate_info):
        image_path = plate_info.get('image_path', '')
        self.current_plate_number = plate_info.get('plate', '')
        self.current_plate_color = plate_info.get('plate_color', '')
        self.current_direction = plate_info.get('direction', 'entry')
        self.current_space_id = plate_info.get('space_id', None)
        self.plate_edit.setText(self.current_plate_number)
        self.color_combo.setCurrentText(self.current_plate_color)
        self.switch_page(0)
        self.show_image(image_path, self.image_label, "path")
        conn = None
        cursor = None
        try:
            conn = mysql.connector.connect(**db_config)
            cursor = conn.cursor(dictionary=True)
            cursor.execute("SELECT plate_id FROM license_plates WHERE plate_number = %s", (self.current_plate_number,))
            plate = cursor.fetchone()
            cursor.fetchall()
            entry_time = datetime.datetime.now()
            if not plate:
                cursor.execute(
                    "INSERT INTO license_plates (plate_number, plate_color, car_img_path) VALUES (%s, %s, %s)",
                    (self.current_plate_number, self.current_plate_color, image_path)
                )
                cursor.fetchall()
                cursor.execute("SELECT plate_id FROM license_plates WHERE plate_number = %s", (self.current_plate_number,))
                plate = cursor.fetchone()
                cursor.fetchall()
            else:
                cursor.execute(
                    "UPDATE license_plates SET car_img_path = %s, plate_color = %s WHERE plate_id = %s",
                    (image_path, self.current_plate_color, plate['plate_id'])
                )
                cursor.fetchall()
            plate_id = plate['plate_id']
            cursor.execute("SELECT record_id, space_id, entry_time FROM parking_records WHERE plate_id = %s AND status = 'parking'", (plate_id,))
            record = cursor.fetchone()
            cursor.fetchall()
            self.result_text.clear()
            if self.current_direction == 'entry':
                if self.current_space_id:
                    cursor.execute("SELECT status FROM parking_spaces WHERE space_id = %s", (self.current_space_id,))
                    space = cursor.fetchone()
                    cursor.fetchall()
                    if space and space['status'] == 'free':
                        cursor.execute(
                            "INSERT INTO parking_records (plate_id, space_id, entry_time, status, plate_number, plate_color) VALUES (%s, %s, %s, %s, %s, %s)",
                            (plate_id, self.current_space_id, entry_time, 'parking', self.current_plate_number, self.current_plate_color)
                        )
                        cursor.fetchall()
                        cursor.execute(
                            "UPDATE parking_spaces SET status = 'occupied', plate_number = %s, plate_color = %s WHERE space_id = %s",
                            (self.current_plate_number, self.current_plate_color, self.current_space_id)
                        )
                        cursor.fetchall()
                    self.result_text.append(
                        f"车牌: {self.current_plate_number} ({self.current_plate_color})\n"
                        f"进入时间: {entry_time.strftime('%Y-%m-%d %H:%M:%S')}\n分配车位: {self.current_space_id}"
                    )
                else:
                    self.result_text.append(f"车辆 {self.current_plate_number} 进入失败：无空闲车位")
            else:
                cursor.execute("SELECT record_id, space_id, entry_time, exit_time FROM parking_records WHERE plate_id = %s AND status = 'completed' ORDER BY exit_time DESC LIMIT 1", (plate_id,))
                out_record = cursor.fetchone()
                cursor.fetchall()
                if out_record:
                    total_amount = self.calculate_fee(out_record['entry_time'], out_record['exit_time'], self.current_plate_color)
                    self.result_text.append(
                        f"车牌: {self.current_plate_number} ({self.current_plate_color})\n"
                        f"车位号: {out_record['space_id']}\n"
                        f"进入时间: {out_record['entry_time'].strftime('%Y-%m-%d %H:%M:%S')}\n"
                        f"离开时间: {out_record['exit_time'].strftime('%Y-%m-%d %H:%M:%S')}\n"
                        f"费用: {total_amount:.2f} 元"
                    )
                else:
                    self.result_text.append(f"车辆 {self.current_plate_number} 出场失败：未找到记录")
            conn.commit()
            if self.animation_window:
                self.animation_window.update_plate_info(plate_info)
        except Exception as e:
            logging.error(f"数据库处理/同步动画窗口错误: {e}")
            self.result_text.append(f"数据库处理/同步动画窗口错误: {e}")
            if conn and conn.is_connected():
                conn.rollback()
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    def handle_payment_confirmed(self, plate_number):
        try:
            if self.animation_window:
                self.animation_window.handle_payment_confirmed()
        except Exception as e:
            logging.error(f"动画窗口处理支付错误: {e}")

    def save_modified_plate(self):
        if not self.current_plate_number:
            QMessageBox.warning(self, "警告", "没有识别到车牌信息")
            return
        modified_plate_number = self.plate_edit.text().strip()
        modified_plate_color = self.color_combo.currentText()
        action_type = self.action_type_combo.currentText()
        now_time = datetime.datetime.now()
        if not modified_plate_number:
            QMessageBox.warning(self, "警告", "车牌号不能为空")
            return

        conn = None
        cursor = None
        try:
            conn = mysql.connector.connect(**db_config)
            cursor = conn.cursor(dictionary=True)

            cursor.execute("SELECT plate_id FROM license_plates WHERE plate_number = %s", (self.current_plate_number,))
            old_plate = cursor.fetchone()

            cursor.execute("SELECT plate_id FROM license_plates WHERE plate_number = %s", (modified_plate_number,))
            new_plate = cursor.fetchone()

            if not new_plate:
                cursor.execute(
                    "INSERT INTO license_plates (plate_number, plate_color, car_img_path, created_at, updated_at) VALUES (%s, %s, %s, %s, %s)",
                    (modified_plate_number, modified_plate_color, self.image_path, now_time, now_time)
                )
                cursor.execute("SELECT plate_id FROM license_plates WHERE plate_number = %s", (modified_plate_number,))
                new_plate = cursor.fetchone()
            else:
                cursor.execute(
                    "UPDATE license_plates SET plate_color = %s, car_img_path = %s, updated_at = %s WHERE plate_id = %s",
                    (modified_plate_color, self.image_path, now_time, new_plate['plate_id'])
                )

            if old_plate and old_plate['plate_id'] != new_plate['plate_id']:
                cursor.execute("DELETE FROM license_plates WHERE plate_id = %s", (old_plate['plate_id'],))

            plate_id = new_plate['plate_id']

            cursor.execute(
                "UPDATE parking_records SET plate_id = %s, plate_number = %s, plate_color = %s WHERE plate_number = %s",
                (plate_id, modified_plate_number, modified_plate_color, self.current_plate_number)
            )

            cursor.execute(
                "UPDATE parking_spaces SET plate_number = %s, plate_color = %s WHERE plate_number = %s",
                (modified_plate_number, modified_plate_color, self.current_plate_number)
            )

            cursor.execute(
                "UPDATE parking_fees SET plate_number = %s, plate_color = %s WHERE plate_number = %s",
                (modified_plate_number, modified_plate_color, self.current_plate_number)
            )

            cursor.execute(
                "SELECT * FROM parking_records WHERE plate_id = %s AND status = 'parking' ORDER BY entry_time DESC LIMIT 1",
                (plate_id,)
            )
            record = cursor.fetchone()

            if action_type == "进场":
                if record:
                    cursor.execute(
                        "UPDATE parking_records SET entry_time = %s, status = 'parking', updated_at = %s WHERE record_id = %s",
                        (now_time, now_time, record['record_id'])
                    )
                    cursor.execute(
                        "UPDATE parking_spaces SET status = 'occupied', plate_number = %s, plate_color = %s, updated_at = %s WHERE space_id = %s",
                        (modified_plate_number, modified_plate_color, now_time, record['space_id'])
                    )
                    self.result_text.setText(
                        f"车辆 {modified_plate_number} ({modified_plate_color}) 进场，车位号: {record['space_id']}\n进场时间已更新为: {now_time.strftime('%Y-%m-%d %H:%M:%S')}"
                    )
                else:
                    cursor.execute("SELECT space_id FROM parking_spaces WHERE status = 'free' LIMIT 1")
                    space = cursor.fetchone()
                    if not space:
                        QMessageBox.warning(self, "警告", "无空闲车位")
                        return
                    space_id = space['space_id']
                    cursor.execute(
                        "INSERT INTO parking_records (plate_id, space_id, entry_time, status, created_at, updated_at, plate_number, plate_color) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (plate_id, space_id, now_time, 'parking', now_time, now_time, modified_plate_number, modified_plate_color)
                    )
                    cursor.execute(
                        "UPDATE parking_spaces SET status = 'occupied', plate_number = %s, plate_color = %s, updated_at = %s WHERE space_id = %s",
                        (modified_plate_number, modified_plate_color, now_time, space_id)
                    )
                    self.result_text.setText(
                        f"车辆 {modified_plate_number} ({modified_plate_color}) 新进场，分配车位: {space_id}\n进场时间: {now_time.strftime('%Y-%m-%d %H:%M:%S')}"
                    )
                conn.commit()
                self.current_plate_number = modified_plate_number
                self.current_plate_color = modified_plate_color
                QMessageBox.information(self, "成功", "车牌信息及操作已保存")
            else:
                if not record:
                    QMessageBox.warning(self, "警告", "该车辆未进场，无法离场")
                    return
                exit_time = now_time
                total_amount = self.calculate_fee(record['entry_time'], exit_time, modified_plate_color)
                cursor.execute(
                    "UPDATE parking_records SET exit_time = %s, status = 'completed', updated_at = %s, plate_number = %s, plate_color = %s WHERE record_id = %s",
                    (exit_time, exit_time, modified_plate_number, modified_plate_color, record['record_id'])
                )
                cursor.execute(
                    "UPDATE parking_spaces SET status = 'free', plate_number = NULL, plate_color = NULL, updated_at = %s WHERE space_id = %s",
                    (exit_time, record['space_id'])
                )
                cursor.execute(
                    "INSERT INTO parking_fees (record_id, total_amount, payment_status, created_at, plate_number, plate_color) VALUES (%s, %s, %s, %s, %s, %s)",
                    (record['record_id'], total_amount, 'unpaid', exit_time, modified_plate_number, modified_plate_color)
                )
                self.result_text.setText(
                    f"车辆 {modified_plate_number} ({modified_plate_color}) 离场\n"
                    f"车位号: {record['space_id']}\n"
                    f"进场时间: {record['entry_time'].strftime('%Y-%m-%d %H:%M:%S')}\n"
                    f"离场时间: {exit_time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                    f"费用: {total_amount:.2f} 元"
                )
                conn.commit()
                self.current_plate_number = modified_plate_number
                self.current_plate_color = modified_plate_color

                sync_data = {
                    'type': 'admin_exit_sync',
                    'plate': modified_plate_number,
                    'plate_color': modified_plate_color,
                    'space_id': record['space_id'],
                    'entry_time': record['entry_time'].strftime('%Y-%m-%d %H:%M:%S'),
                    'exit_time': exit_time.strftime('%Y-%m-%d %H:%M:%S'),
                    'total_amount': float(total_amount)
                }
                try:
                    data_json = json.dumps(sync_data) + '\n'
                    client_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    client_socket.settimeout(2)
                    client_socket.connect(('127.0.0.1', 12346))
                    client_socket.sendall(data_json.encode('utf-8'))
                    client_socket.close()
                    logging.debug(f"同步消息发送成功: {data_json}")
                except Exception as e:
                    logging.error(f"同步到用户端失败: {str(e)}")
                    for attempt in range(2):
                        try:
                            data_json = json.dumps(sync_data) + '\n'
                            client_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                            client_socket.settimeout(2)
                            client_socket.connect(('127.0.0.1', 12346))
                            client_socket.sendall(data_json.encode('utf-8'))
                            client_socket.close()
                            logging.debug(f"重试第 {attempt + 1} 次发送成功: {data_json}")
                            break
                        except Exception as retry_err:
                            logging.error(f"重试第 {attempt + 1} 次失败: {str(retry_err)}")
                            if attempt == 1:
                                QMessageBox.warning(self, "警告", f"无法同步到用户端: {str(retry_err)}")
        except mysql.connector.Error as db_err:
            logging.error(f"保存修改车牌错误: {str(db_err)}")
            QMessageBox.critical(self, "错误", f"保存修改车牌失败: {str(db_err)}")
            if conn and conn.is_connected():
                conn.rollback()
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    def calculate_fee(self, entry_time, exit_time, plate_color):
        conn = None
        cursor = None
        try:
            duration_minutes = (exit_time - entry_time).total_seconds() / 60
            hours = max(1, math.ceil(duration_minutes / 60))
            conn = mysql.connector.connect(**db_config)
            cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT plate_color, time_range, first_hour, additional_hour, 
                       CASE WHEN discount_enabled THEN discount_percent ELSE 0.0 END AS discount
                FROM billing_rules
                ORDER BY rule_id
            """)
            rules = cursor.fetchall()
            if not rules:
                rules = [
                    {"plate_color": "蓝", "time_range": "00:00-24:00", "first_hour": 5.0, "additional_hour": 2.0, "discount": 0.0},
                    {"plate_color": "绿", "time_range": "00:00-24:00", "first_hour": 5.0, "additional_hour": 2.0, "discount": 10.0}
                ]
                logging.warning("未找到计费规则，使用默认规则")
            current_hour = exit_time.hour
            for rule in rules:
                if rule['plate_color'] == plate_color:
                    time_start, time_end = map(lambda x: int(x.split(':')[0]), rule['time_range'].split('-'))
                    if time_start <= current_hour <= time_end or (
                            time_end < time_start and (current_hour >= time_start or current_hour <= time_end)):
                        total = rule['first_hour'] + (hours - 1) * rule['additional_hour']
                        total *= (1 - rule['discount'] / 100)
                        return float(total)
            return 0.0
        except mysql.connector.Error as e:
            logging.error(f"读取收费规则错误: {e}")
            return 0.0
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    def export_report(self):
        file_path, _ = QFileDialog.getSaveFileName(self, "保存Excel报表", "停车场报表.xlsx", "Excel Files (*.xlsx)")
        if not file_path:
            return
        if not file_path.endswith('.xlsx'):
            file_path += '.xlsx'
        try:
            conn = mysql.connector.connect(**db_config)
            cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT
                    lp.plate_number AS 车牌号,
                    lp.plate_color AS 车牌颜色,
                    pr.status AS 停车状态,
                    ps.space_number AS 停车车位号,
                    pr.entry_time AS 进场时间,
                    pr.exit_time AS 出场时间,
                    pf.total_amount AS 费用,
                    pf.payment_status AS 支付状态
                FROM parking_records pr
                LEFT JOIN license_plates lp ON pr.plate_id = lp.plate_id
                LEFT JOIN parking_spaces ps ON pr.space_id = ps.space_id
                LEFT JOIN parking_fees pf ON pr.record_id = pf.record_id
                ORDER BY pr.entry_time DESC
            """)
            rows = cursor.fetchall()
            df = pd.DataFrame(rows)
            df.to_excel(file_path, index=False)
            QMessageBox.information(self, "导出成功", f"报表已保存到: {file_path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", f"导出Excel报表失败: {str(e)}")
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    def export_report_pdf(self):
        pdf_path, _ = QFileDialog.getSaveFileName(self, "保存PDF报表", "停车场报表.pdf", "PDF Files (*.pdf)")
        if not pdf_path:
            return
        if not pdf_path.endswith('.pdf'):
            pdf_path += '.pdf'
        try:
            font_path = os.path.abspath("SimHei.ttf")
            pdfmetrics.registerFont(TTFont("SimHei", font_path))
            conn = mysql.connector.connect(**db_config)
            cursor = conn.cursor(dictionary=True)
            cursor.execute("""
                SELECT
                    lp.plate_number AS 车牌号,
                    lp.plate_color AS 车牌颜色,
                    pr.status AS 停车状态,
                    ps.space_number AS 停车车位号,
                    pr.entry_time AS 进场时间,
                    pr.exit_time AS 出场时间,
                    pf.total_amount AS 费用,
                    pf.payment_status AS 支付状态
                FROM parking_records pr
                LEFT JOIN license_plates lp ON pr.plate_id = lp.plate_id
                LEFT JOIN parking_spaces ps ON pr.space_id = ps.space_id
                LEFT JOIN parking_fees pf ON pr.record_id = pf.record_id
                ORDER BY pr.entry_time DESC
            """)
            rows = cursor.fetchall()
            df = pd.DataFrame(rows)
            data = [df.columns.tolist()] + df.values.tolist()
            doc = SimpleDocTemplate(pdf_path, pagesize=A4)
            table = Table(data, repeatRows=1)
            table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'SimHei'),
                ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('FONTSIZE', (0, 0), (-1, -1), 8),
                ('ROWHEIGHT', (0, 0), (-1, -1), 12)
            ]))
            doc.build([table])
            QMessageBox.information(self, "导出成功", f"PDF报表已保存到: {pdf_path}")
        except Exception as e:
            QMessageBox.critical(self, "导出失败", f"导出PDF报表失败: {str(e)}")
        finally:
            if cursor:
                cursor.close()
            if conn and conn.is_connected():
                conn.close()

    def show_image(self, img_data, label, flag):
        try:
            if flag == "path":
                img = cv2.imdecode(np.fromfile(img_data, dtype=np.uint8), -1)
            else:
                img = img_data.copy()
            if img is None or img.size == 0:
                raise ValueError("图像数据无效")
            img_h, img_w = img.shape[:2]
            label_w, label_h = label.width(), label.height()
            scale = min(label_w / img_w, label_h / img_h)
            new_w, new_h = int(img_w * scale), int(img_h * scale)
            interpolation = cv2.INTER_CUBIC if scale > 1.0 else cv2.INTER_AREA
            img_resized = cv2.resize(img, (new_w, new_h), interpolation=interpolation)
            img_rgb = cv2.cvtColor(img_resized, cv2.COLOR_BGR2RGB)
            q_img = QImage(
                img_rgb.data, new_w, new_h, new_w * 3, QImage.Format_RGB888
            )
            label.setPixmap(QPixmap.fromImage(q_img))
        except Exception as e:
            logging.error(f"图像显示错误: {str(e)}")
            label.setText("图像显示失败")

    def closeEvent(self, event):
        self.server_thread.stop()
        self.server_thread.join()
        if self.animation_window:
            self.animation_window.close()
        event.accept()

if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = LicensePlateRecognizer()
    window.show()
    sys.exit(app.exec_())