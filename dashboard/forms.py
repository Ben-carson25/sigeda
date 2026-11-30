"""Formulaires d'administration : UC-02 (comptes) et UC-10 (circuits de validation)."""
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.forms import inlineformset_factory

from accounts.models import Entite, Utilisateur
from documents.models import TypeDocument
from workflows.models import CircuitValidation, EtapeCircuit


class UtilisateurForm(forms.ModelForm):
    password1 = forms.CharField(label='Mot de passe', required=False, strip=False,
                                widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))
    password2 = forms.CharField(label='Confirmation du mot de passe', required=False, strip=False,
                                widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}))

    class Meta:
        model = Utilisateur
        fields = ['first_name', 'last_name', 'username', 'matricule', 'email', 'role', 'entite', 'actif']
        labels = {
            'first_name': 'Prénom', 'last_name': 'Nom', 'username': 'Identifiant de connexion',
            'matricule': 'Matricule', 'email': 'Adresse e-mail', 'role': 'Profil',
            'entite': 'Entité de rattachement', 'actif': 'Compte actif',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['first_name'].required = True
        self.fields['last_name'].required = True
        self.fields['entite'].required = True
        self.fields['entite'].queryset = Entite.objects.filter(actif=True)
        self.fields['entite'].empty_label = 'Choisir une entité'
        self.fields['username'].help_text = ''
        self.fields['matricule'].required = True
        if not self.instance.pk:
            self.fields['password1'].required = True
            self.fields['password2'].required = True
            self.fields['actif'].initial = True
        else:
            self.fields['password1'].help_text = 'Laisser vide pour conserver le mot de passe actuel.'

    def clean_matricule(self):
        return (self.cleaned_data.get('matricule') or '').strip()

    def clean(self):
        data = super().clean()
        p1, p2 = data.get('password1'), data.get('password2')
        if p1 or p2:
            if p1 != p2:
                self.add_error('password2', 'Les deux mots de passe ne correspondent pas.')
            else:
                try:
                    validate_password(p1, self.instance)
                except forms.ValidationError as e:
                    self.add_error('password1', e)
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        user.is_active = self.cleaned_data['actif']
        if self.cleaned_data.get('password1'):
            user.set_password(self.cleaned_data['password1'])
        if commit:
            user.save()
        return user


class CircuitForm(forms.ModelForm):
    type_document = forms.ChoiceField(
        label='Type de document', required=False,
        choices=[('', 'Tous les types')] + list(TypeDocument.choices))

    class Meta:
        model = CircuitValidation
        fields = ['nom', 'entite', 'type_document', 'delai_max', 'actif']
        labels = {'nom': 'Nom du circuit', 'entite': 'Entité', 'delai_max': 'Délai maximal (jours)',
                  'actif': 'Circuit actif'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['entite'].queryset = Entite.objects.filter(actif=True)
        self.fields['entite'].empty_label = 'Choisir une entité'
        self.fields['delai_max'].min_value = 1
        self.fields['delai_max'].widget.attrs['min'] = 1

    def clean_delai_max(self):
        v = self.cleaned_data['delai_max']
        if v < 1:
            raise forms.ValidationError('Le délai doit être d\'au moins 1 jour.')
        return v


class EtapeForm(forms.ModelForm):
    class Meta:
        model = EtapeCircuit
        fields = ['ordre', 'libelle', 'type_etape', 'validateur', 'delai_jours']
        labels = {'ordre': 'N°', 'libelle': 'Libellé', 'type_etape': 'Nature',
                  'validateur': 'Validateur', 'delai_jours': 'Délai (j)'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['ordre'].required = False
        self.fields['validateur'].queryset = Utilisateur.objects.filter(
            role='VALIDATEUR', is_active=True).order_by('last_name', 'first_name')
        self.fields['validateur'].label_from_instance = \
            lambda u: f"{u.get_full_name() or u.username} ({u.matricule or u.username})"
        self.fields['validateur'].empty_label = 'Choisir'
        self.fields['delai_jours'].widget.attrs['min'] = 1


class BaseEtapeFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        ordres, remplies = [], 0
        for f in self.forms:
            if not f.has_changed() or f.cleaned_data.get('DELETE'):
                continue
            remplies += 1
            o = f.cleaned_data.get('ordre')
            if o:
                if o < 1:
                    f.add_error('ordre', 'Doit être supérieur ou égal à 1.')
                elif o in ordres:
                    raise forms.ValidationError('Deux étapes ont le même numéro d\'ordre.')
                ordres.append(o)
            if (f.cleaned_data.get('delai_jours') or 0) < 1:
                f.add_error('delai_jours', 'Au moins 1 jour.')
        if remplies == 0:
            raise forms.ValidationError('Un circuit doit comporter au moins une étape de validation.')


def etape_formset(extra=0):
    return inlineformset_factory(
        CircuitValidation, EtapeCircuit, form=EtapeForm, formset=BaseEtapeFormSet,
        extra=extra, can_delete=True)
