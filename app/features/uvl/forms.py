from flask_wtf import FlaskForm
from wtforms import FieldList, FormField, SelectField, StringField, TextAreaField
from wtforms.validators import URL, DataRequired, Optional, Regexp

from app.features.dataset.forms import AuthorForm, DataSetEditForm, DataSetMetadataForm
from app.features.dataset.models import DataSetType, PublicationType


class FeatureModelForm(FlaskForm):
    data_set_filename = StringField(
        "UVL Filename", validators=[DataRequired(), Regexp(r".*\.uvl\Z", message="Select a UVL file.")]
    )
    title = StringField("Title", validators=[Optional()])
    desc = TextAreaField("Description", validators=[Optional()])
    publication_type = SelectField(
        "Publication type",
        choices=[(pt.value, pt.name.replace("_", " ").title()) for pt in PublicationType],
        validators=[Optional()],
    )
    publication_doi = StringField("Publication DOI", validators=[Optional(), URL()])
    tags = StringField("Tags (separated by commas)")
    version = StringField("UVL Version")
    authors = FieldList(FormField(AuthorForm))

    class Meta:
        csrf = False  # disable CSRF because is subform

    def get_authors(self):
        return [author.get_author() for author in self.authors]

    def get_fmmetadata(self):
        return {
            "data_set_filename": self.data_set_filename.data,
            "title": self.title.data or "",
            "description": self.desc.data or "",
            "publication_type": PublicationType(self.publication_type.data or PublicationType.NONE.value),
            "publication_doi": self.publication_doi.data,
            "tags": self.tags.data,
            "uvl_version": self.version.data,
        }


class DataSetForm(DataSetMetadataForm):
    dataset_doi = StringField("Dataset DOI", validators=[Optional(), URL()])
    feature_models = FieldList(FormField(FeatureModelForm), min_entries=1)

    type = SelectField(
        "Type",
        choices=[(DataSetType.UVL.value, "UVL")],
        validators=[DataRequired()],
    )

    def get_dsmetadata(self):
        return {**super().get_dsmetadata(), "dataset_doi": self.dataset_doi.data}

    def get_feature_models(self):
        return [fm.get_feature_model() for fm in self.feature_models]


class UvlDataSetEditForm(DataSetEditForm):
    """Edit UVL dataset metadata without replacing the feature models."""
