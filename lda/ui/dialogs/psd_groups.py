"""Edit the ordered voltage plateaus for a PSD noise check."""
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QSpinBox, QTableWidget, QVBoxLayout)


class NoiseGroupsDialog(QDialog):
    def __init__(self, groups, settle, stage, segment, parent):
        super().__init__(parent)
        self.setWindowTitle("PSD noise check")
        self.run_requested = False
        self.resize(450, 370)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.stage = QComboBox()
        self.stage.addItems(["Membrane baseline", "Open pipette", "Peptide present"])
        self.stage.setCurrentText(stage)
        form.addRow("Stage", self.stage)
        self.count = QSpinBox()
        self.count.setRange(1, 256)
        form.addRow("Number of groups", self.count)
        self.settle = self.number(0, 3600, settle)
        form.addRow("Settling time before each group (s)", self.settle)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Voltage (mV)", "Record (s)"])
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.count.valueChanged.connect(self.resize_groups)
        self.count.setValue(len(groups))
        self.resize_groups(len(groups))
        for row, (voltage, seconds) in enumerate(groups):
            self.table.cellWidget(row, 0).setValue(voltage)
            self.table.cellWidget(row, 1).setValue(seconds)
        display = QFormLayout()
        layout.addLayout(display)
        self.segment = QComboBox()
        self.segment.addItems(["4096", "16384"])
        self.segment.setCurrentText(str(segment))
        display.addRow("Live PSD segment (samples)", self.segment)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        run = buttons.addButton("Run noise check", QDialogButtonBox.ActionRole)
        run.clicked.connect(self.accept_run)
        buttons.button(QDialogButtonBox.Save).setText("Save settings")
        buttons.button(QDialogButtonBox.Save).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept_run(self):
        self.run_requested = True
        self.accept()

    @staticmethod
    def number(minimum, maximum, value):
        box = QDoubleSpinBox()
        box.setDecimals(3)
        box.setRange(minimum, maximum)
        box.setValue(value)
        return box

    def resize_groups(self, count):
        old = self.table.rowCount()
        self.table.setRowCount(count)
        for row in range(old, count):
            self.table.setCellWidget(row, 0, self.number(-10000, 10000, 0))
            self.table.setCellWidget(row, 1, self.number(0.001, 86400, 10))

    def groups(self):
        return [(self.table.cellWidget(i, 0).value(), self.table.cellWidget(i, 1).value())
                for i in range(self.table.rowCount())]
