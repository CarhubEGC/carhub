from flask_wtf.file import FileField, FileRequired
from wtforms import StringField
from wtforms.validators import DataRequired, Length

from app.features.dataset.forms import DataSetEditForm, DataSetMetadataForm


class CarDataSetForm(DataSetMetadataForm):
    title = StringField("Title", validators=[DataRequired(), Length(max=120)])
    tags = StringField("Tags (separated by commas)", validators=[Length(max=120)])
    csv_file = FileField("Car CSV", validators=[FileRequired()])


class CarDataSetEditForm(DataSetEditForm):
    title = StringField("Title", validators=[DataRequired(), Length(max=120)])
    tags = StringField("Tags (separated by commas)", validators=[Length(max=120)])
