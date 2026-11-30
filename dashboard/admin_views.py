"""Interface d'administration du SIGEDA, réservée au profil Administrateur.
UC-02 : gestion des comptes et des profils par entité ;
UC-10 : paramétrage des circuits de validation sans modification du code source."""
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from accounts.models import Entite, Utilisateur
from workflows.models import CircuitValidation, JournalAudit, Workflow

from .forms import CircuitForm, UtilisateurForm, etape_formset


class AdministrateurRequis(LoginRequiredMixin, View):
    login_url = '/login/'

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.role != 'ADMIN':
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


# ---------------------------------------------------------------- UC-02
class UtilisateursView(AdministrateurRequis):
    def get(self, request):
        qs = Utilisateur.objects.select_related('entite').order_by('last_name', 'first_name')
        q = request.GET.get('q', '').strip()
        role = request.GET.get('role', '')
        entite = request.GET.get('entite', '')
        statut = request.GET.get('statut', '')
        if q:
            qs = qs.filter(Q(first_name__icontains=q) | Q(last_name__icontains=q) |
                           Q(username__icontains=q) | Q(matricule__icontains=q))
        if role:
            qs = qs.filter(role=role)
        if entite:
            qs = qs.filter(entite_id=entite)
        if statut == 'actif':
            qs = qs.filter(actif=True)
        elif statut == 'inactif':
            qs = qs.filter(actif=False)
        return render(request, 'dashboard/administration/utilisateurs.html', {
            'utilisateurs': qs, 'q': q, 'role': role, 'entite_filtre': entite, 'statut': statut,
            'roles': Utilisateur.ROLE_CHOICES, 'entites': Entite.objects.filter(actif=True),
        })


class UtilisateurEditionView(AdministrateurRequis):
    def _objet(self, pk):
        return get_object_or_404(Utilisateur, pk=pk) if pk else None

    def get(self, request, pk=None):
        obj = self._objet(pk)
        return render(request, 'dashboard/administration/utilisateur_form.html',
                      {'form': UtilisateurForm(instance=obj), 'obj': obj})

    def post(self, request, pk=None):
        obj = self._objet(pk)
        form = UtilisateurForm(request.POST, instance=obj)
        # Garde-fou : un administrateur ne peut pas se retirer ses propres droits
        if obj and obj.pk == request.user.pk:
            if form.is_valid() and (form.cleaned_data['role'] != 'ADMIN' or not form.cleaned_data['actif']):
                form.add_error(None, 'Vous ne pouvez pas retirer votre profil Administrateur '
                                     'ni désactiver votre propre compte.')
        if form.is_valid():
            user = form.save()
            JournalAudit.enregistrer(
                request.user, 'ADMINISTRATION',
                f"{'Création' if obj is None else 'Modification'} du compte {user.username} "
                f"({user.get_role_display()}, {user.entite})", request)
            messages.success(request, f"Compte « {user.username} » {'créé' if obj is None else 'mis à jour'}.")
            return redirect('admin-utilisateurs')
        return render(request, 'dashboard/administration/utilisateur_form.html', {'form': form, 'obj': obj})


class UtilisateurActivationView(AdministrateurRequis):
    def post(self, request, pk):
        user = get_object_or_404(Utilisateur, pk=pk)
        if user.pk == request.user.pk:
            messages.error(request, 'Vous ne pouvez pas désactiver votre propre compte.')
            return redirect('admin-utilisateurs')
        user.actif = not user.actif
        user.is_active = user.actif
        user.save(update_fields=['actif', 'is_active'])
        JournalAudit.enregistrer(
            request.user, 'ADMINISTRATION',
            f"{'Activation' if user.actif else 'Désactivation'} du compte {user.username}", request)
        messages.success(request, f"Compte « {user.username} » {'activé' if user.actif else 'désactivé'}.")
        return redirect('admin-utilisateurs')


# ---------------------------------------------------------------- UC-10
class CircuitsView(AdministrateurRequis):
    def get(self, request):
        circuits = (CircuitValidation.objects.select_related('entite')
                    .annotate(nb_etapes=Count('etapes', distinct=True))
                    .order_by('entite__libelle', 'nom'))
        utilises = set(Workflow.objects.values_list('circuit_id', flat=True))
        return render(request, 'dashboard/administration/circuits.html',
                      {'circuits': circuits, 'utilises': utilises})


class CircuitEditionView(AdministrateurRequis):
    def _objet(self, pk):
        return get_object_or_404(CircuitValidation, pk=pk) if pk else None

    def _contexte(self, request, obj, form, formset, verrouille):
        return {'form': form, 'formset': formset, 'obj': obj, 'verrouille': verrouille,
                'etapes': obj.etapes.select_related('validateur') if obj else []}

    def get(self, request, pk=None):
        obj = self._objet(pk)
        verrouille = bool(obj and Workflow.objects.filter(circuit=obj).exists())
        formset = None
        if not verrouille:
            formset = etape_formset(extra=3 if obj is None else 1)(instance=obj or CircuitValidation())
        return render(request, 'dashboard/administration/circuit_form.html',
                      self._contexte(request, obj, CircuitForm(instance=obj), formset, verrouille))

    def post(self, request, pk=None):
        obj = self._objet(pk)
        verrouille = bool(obj and Workflow.objects.filter(circuit=obj).exists())
        form = CircuitForm(request.POST, instance=obj)
        formset = None if verrouille else etape_formset()(request.POST, instance=obj or CircuitValidation())
        if form.is_valid() and (verrouille or formset.is_valid()):
            with transaction.atomic():
                circuit = form.save()
                if not verrouille:
                    formset.instance = circuit
                    etapes = formset.save(commit=False)
                    for e in formset.deleted_objects:
                        e.delete()
                    # numérotation : les étapes sans numéro prennent la suite
                    existants = {e.ordre for e in circuit.etapes.all()
                                 if e.pk not in {x.pk for x in formset.deleted_objects}}
                    suivant = max(existants | {f.cleaned_data.get('ordre') or 0
                                               for f in formset.forms if f.has_changed()} | {0}) + 1
                    for e in etapes:
                        if not e.ordre:
                            e.ordre = suivant
                            suivant += 1
                        e.circuit = circuit
                        e.save()
            JournalAudit.enregistrer(
                request.user, 'ADMINISTRATION',
                f"{'Création' if obj is None else 'Modification'} du circuit « {circuit.nom} » "
                f"({circuit.entite})", request)
            messages.success(request, f"Circuit « {circuit.nom} » {'créé' if obj is None else 'mis à jour'}.")
            return redirect('admin-circuits')
        return render(request, 'dashboard/administration/circuit_form.html',
                      self._contexte(request, obj, form, formset, verrouille))


class CircuitActivationView(AdministrateurRequis):
    def post(self, request, pk):
        c = get_object_or_404(CircuitValidation, pk=pk)
        c.actif = not c.actif
        c.save(update_fields=['actif'])
        JournalAudit.enregistrer(
            request.user, 'ADMINISTRATION',
            f"{'Activation' if c.actif else 'Désactivation'} du circuit « {c.nom} »", request)
        messages.success(request, f"Circuit « {c.nom} » {'activé' if c.actif else 'désactivé'}.")
        return redirect('admin-circuits')
