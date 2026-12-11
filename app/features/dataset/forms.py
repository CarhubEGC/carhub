import re

from flask_wtf import FlaskForm
from wtforms import FieldList, FormField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import URL, DataRequired, Length, Optional, ValidationError

from app.features.dataset.models import PublicationType


class AuthorForm(FlaskForm):
    name = StringField("Name", validators=[DataRequired()])
    affiliation = StringField("Affiliation")
    orcid = StringField("ORCID")
    gnd = StringField("GND")

    class Meta:
        csrf = False  # disable CSRF because is subform

    def get_author(self):
        return {
            "name": self.name.data,
            "affiliation": self.affiliation.data,
            "orcid": self.orcid.data,
        }


class DataSetMetadataForm(FlaskForm):
    title = StringField("Title", validators=[DataRequired()])
    desc = TextAreaField("Description", validators=[DataRequired()])
    publication_type = SelectField(
        "Publication type",
        choices=[(pt.value, pt.name.replace("_", " ").title()) for pt in PublicationType],
        validators=[DataRequired()],
    )
    publication_doi = StringField("Publication DOI", validators=[Optional(), URL()])
    tags = StringField("Tags (separated by commas)")
    authors = FieldList(FormField(AuthorForm))

    submit = SubmitField("Submit")

    def get_dsmetadata(self):

        publication_type_converted = self.convert_publication_type(self.publication_type.data)

        return {
            "title": self.title.data,
            "description": self.desc.data,
            "publication_type": publication_type_converted,
            "publication_doi": self.publication_doi.data,
            "tags": self.tags.data,
        }

    def convert_publication_type(self, value):
        for pt in PublicationType:
            if pt.value == value:
                return pt.name
        return "NONE"

    def get_authors(self):
        return [author.get_author() for author in self.authors]


class DataSetEditForm(FlaskForm):
    title = StringField("Title", validators=[DataRequired()])
    desc = TextAreaField("Description", validators=[DataRequired()])
    tags = StringField("Tags (separated by commas)")
    publication_doi = StringField(
        "Related publication DOI",
        filters=[lambda value: value.strip() if value else value],
        validators=[Optional(), Length(max=120)],
    )
    authors = FieldList(FormField(AuthorForm), min_entries=1)
    submit = SubmitField("Save changes")

    def validate_publication_doi(self, field):
        if re.fullmatch(r"10\.\d{4,9}/\S+", field.data):
            return
        message = "Enter a DOI or an HTTP(S) link."
        if not field.data.lower().startswith(("https://", "http://")):
            raise ValidationError(message)
        URL(message=message)(self, field)

    def get_dsmetadata(self):
        return {
            "title": self.title.data,
            "description": self.desc.data,
            "tags": self.tags.data,
            **({"publication_doi": self.publication_doi.data or None} if self.publication_doi.raw_data else {}),
        }

    def get_authors(self):
        return [author.get_author() for author in self.authors]
