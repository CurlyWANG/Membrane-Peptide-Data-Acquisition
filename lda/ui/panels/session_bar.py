"""Session bar: experiment, pipette, trial type and number, trial label, operator and date."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QInputDialog, QLineEdit, QSizePolicy, QSpinBox, QWidget

from ..widgets.common import caption, vsep


class PadSpin(QSpinBox):
    def __init__(self, digits, lo=1, hi=99999):
        super().__init__()
        self.digits = digits
        self.setRange(lo, hi)
        self.setFixedWidth(52)
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def textFromValue(self, v):
        return f"{v:0{self.digits}d}"


class SessionBar(QWidget):
    experiment_changed = Signal()

    def __init__(self, ws, theme, recent_ids=None, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionBar")
        self.ws = ws
        self.recent_ids = list(recent_ids or [])
        lay = QGridLayout(self)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setHorizontalSpacing(7)
        lay.setVerticalSpacing(2)
        lay.setAlignment(Qt.AlignVCenter)

        self.exp = QComboBox()
        self.exp.setEditable(True)
        self.exp.setMinimumContentsLength(10)
        self.exp.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.exp.setMinimumWidth(190)
        self.exp.setToolTip("Experiment ID (folder name). Type a new ID or pick a recent one.")
        self.exp.lineEdit().editingFinished.connect(self._exp_edited)
        self.exp.activated.connect(lambda _i: self._exp_edited())
        self.pip = PadSpin(2, 1, 999)
        self.pip.setToolTip("Pipette number. Stepping up by one starts a new pipette: solution, lipid and "
                            "peptide details are kept, pipette-specific fields are cleared.")
        self.pip.valueChanged.connect(self._pip_changed)
        self.trial = QComboBox()
        self.trial.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.trial.setMinimumContentsLength(5)
        self.trial.setToolTip("Recording type · AP = Approach, LT = Lift, DT = Detection")
        self.trial.activated.connect(self._trial_selected)
        self.trial_no = PadSpin(3, 0)
        self.trial_no.setToolTip("Number of the next file of this trial type. Existing files are never "
                                 "overwritten: a number already on disk is skipped.")
        self.trial_no.valueChanged.connect(self._trial_no_changed)
        self.trial_label = QLineEdit()
        self.trial_label.setPlaceholderText("e.g. bare, 1st site")
        self.trial_label.setToolTip("Optional text at the end of the trial name, before the file number")
        self.trial_label.textChanged.connect(self._label_changed)
        self.exp.setMaximumWidth(240)
        self.trial_label.setMinimumWidth(190)
        for column, title, widget in ((0, "Experiment", self.exp), (1, "Pipette", self.pip),
                                      (3, "Trial type", self.trial), (4, "Trial", self.trial_no),
                                      (5, "Label", self.trial_label)):
            label = caption(title)
            label.setBuddy(widget)
            lay.addWidget(label, 0, column)
            widget.setSizePolicy(widget.sizePolicy().horizontalPolicy(), QSizePolicy.Preferred)
            lay.addWidget(widget, 1, column)
        lay.addWidget(vsep(), 0, 2, 2, 1)
        lay.setColumnStretch(0, 1)
        lay.setColumnStretch(5, 1)
        self.refresh()

    def refresh(self):
        e = self.ws.experiment
        for w in (self.exp, self.pip, self.trial, self.trial_no):
            w.blockSignals(True)
        ids = [e.experiment_id] + [i for i in self.recent_ids if i != e.experiment_id]
        self.exp.clear()
        self.exp.addItems(ids[:12])
        self.exp.setCurrentIndex(0)
        self.exp.lineEdit().setCursorPosition(0)
        self.pip.setValue(e.pipette)
        self.trial.clear()
        self.trial.addItems(e.trial_types)
        self.trial.addItem("Add type…")
        self.trial.setCurrentIndex(max(0, self.trial.findText(self.ws.trial_type)))
        try:
            self.trial_no.setValue(e.next_number(self.ws.trial_type))
        except (ValueError, RuntimeError):
            pass
        for w in (self.exp, self.pip, self.trial, self.trial_no):
            w.blockSignals(False)
        self.trial_label.setText(e.trial_label)

    def _label_changed(self, text):
        self.ws.experiment.trial_label = text

    def update_next(self):
        self.trial_no.blockSignals(True)
        try:
            self.trial_no.setValue(self.ws.experiment.next_number(self.ws.trial_type))
        except (ValueError, RuntimeError):
            pass
        self.trial_no.blockSignals(False)

    def _sample(self):
        return self.ws.sample_index if self.ws.monitoring else None

    def _set_md(self, group, key, value):
        md = self.ws.experiment.snapshot()
        if str(md[group].get(key, "")) != str(value):
            md[group][key] = value
            self.ws.experiment.update(md, self._sample())
            self.experiment_changed.emit()

    def _exp_edited(self):
        text = self.exp.currentText().strip()
        if text and text != self.ws.experiment.experiment_id:
            if text not in self.recent_ids:
                self.recent_ids.insert(0, self.ws.experiment.experiment_id)
            self._set_md("experiment", "id", text)
            self.refresh()

    def _pip_changed(self, v):
        e = self.ws.experiment
        if v == e.pipette + 1:
            e.new_pipette()
            self.ws.add_event("New pipette", f"Pipette {v:02d}", internal=True)
        else:
            md = e.snapshot()
            md["pipette"]["number"] = v
            e.update(md, self._sample())
        self.experiment_changed.emit()
        self.refresh()

    def _trial_selected(self, i):
        if self.trial.itemText(i) == "Add type…":
            name, ok = QInputDialog.getText(self, "Add trial type", "Prefix (e.g. CV)")
            if ok and name.strip():
                self.ws.experiment.add_trial_type(name.strip())
                self.ws.trial_type = name.strip()
                self.experiment_changed.emit()
        else:
            self.ws.trial_type = self.trial.itemText(i)
            self.experiment_changed.emit()
        self.refresh()

    def _trial_no_changed(self, v):
        self.ws.experiment.set_counter(self.ws.trial_type, v)
        self.experiment_changed.emit()
