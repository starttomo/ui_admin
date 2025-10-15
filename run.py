# run.py
import sys
from PyQt5.QtWidgets import QApplication
from ui_admin import LicensePlateRecognizer

import logging

logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(levelname)s - %(message)s')

if __name__ == '__main__':
    app = QApplication(sys.argv)
    admin_window = LicensePlateRecognizer()

    admin_window.show()

    sys.exit(app.exec_())