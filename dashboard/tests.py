"""Tests des vues web : profils, décision du validateur, nouvelle version, rapport."""
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from accounts.models import Entite, Utilisateur
from documents.models import Document, VersionDocument
from workflows.models import ActionWorkflow, CircuitValidation, EtapeCircuit, Workflow


class BaseCase(TestCase):
    def setUp(self):
        self.siege = Entite.objects.get(code='SIEGE')
        self.ci = Entite.objects.get(code='REP-CI')
        mk = lambda u, role, ent=None: Utilisateur.objects.create_user(
            username=u, password='x', matricule=u, role=role, entite=ent or self.siege)
        self.gest = mk('gest', 'GESTIONNAIRE')
        self.valid = mk('valid', 'VALIDATEUR')
        self.agent = mk('agent', 'AGENT')
        self.resp = mk('resp', 'RESPONSABLE')
        self.admin = mk('adm', 'ADMIN')
        self.gest_ci = mk('gest_ci', 'GESTIONNAIRE', self.ci)
        self.doc = Document.objects.create(
            titre='MEI test', type_document='MEI', entite_emettrice=self.siege,
            auteur=self.gest, date_document=date(2026, 7, 1), statut='EN_VALIDATION')
        VersionDocument.objects.create(
            document=self.doc, numero_version='1.0', auteur=self.gest,
            fichier=SimpleUploadedFile('a.pdf', b'%PDF-1.4 test'))
        circuit = CircuitValidation.objects.create(nom='C', entite=self.siege)
        self.etape = EtapeCircuit.objects.create(
            circuit=circuit, ordre=1, libelle='Avis', type_etape='AVIS', validateur=self.valid)
        self.wf = Workflow.objects.create(document=self.doc, circuit=circuit, etape_courante=self.etape)


class ProfilsTest(BaseCase):
    def test_cinq_profils(self):
        roles = {r for r, _ in Utilisateur.ROLE_CHOICES}
        self.assertEqual(roles, {'ADMIN', 'GESTIONNAIRE', 'VALIDATEUR', 'AGENT', 'RESPONSABLE'})

    def test_responsable_vue_transversale(self):
        self.assertTrue(self.resp.peut_acceder(self.doc))
        self.assertFalse(self.gest_ci.peut_acceder(self.doc))

    def test_agent_ne_peut_pas_deposer(self):
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get('/documents/deposer/').status_code, 403)

    def test_gestionnaire_peut_deposer(self):
        self.client.force_login(self.gest)
        self.assertEqual(self.client.get('/documents/deposer/').status_code, 200)

    def test_autre_entite_refusee_sur_document(self):
        self.client.force_login(self.gest_ci)
        self.assertEqual(self.client.get(f'/documents/{self.doc.pk}/').status_code, 403)


class DecisionValidateurTest(BaseCase):
    def decider(self, user, action, commentaire=''):
        self.client.force_login(user)
        return self.client.post(f'/workflows/{self.wf.pk}/',
                                {'type_action': action, 'commentaire': commentaire})

    def test_renvoyer_en_correction(self):
        self.decider(self.valid, 'RENVOYE', 'À corriger')
        self.wf.refresh_from_db(); self.doc.refresh_from_db()
        self.assertEqual(self.wf.statut, 'EN_CORRECTION')
        self.assertEqual(self.doc.statut, 'BROUILLON')
        self.assertTrue(ActionWorkflow.objects.filter(type_action='RENVOYE').exists())

    def test_rejet_sans_commentaire_refuse(self):
        self.decider(self.valid, 'REJETE', '')
        self.wf.refresh_from_db()
        self.assertEqual(self.wf.statut, 'EN_COURS')

    def test_rejet_avec_commentaire(self):
        self.decider(self.valid, 'REJETE', 'Non conforme')
        self.wf.refresh_from_db()
        self.assertEqual(self.wf.statut, 'REJETE')

    def test_autre_utilisateur_ne_peut_pas_decider(self):
        self.assertEqual(self.decider(self.gest, 'APPROUVE').status_code, 403)

    def test_decision_tracee_au_journal(self):
        from workflows.models import JournalAudit
        self.decider(self.valid, 'APPROUVE')
        self.assertTrue(JournalAudit.objects.filter(type_operation='DECISION').exists())


class NouvelleVersionTest(BaseCase):
    def test_nouvelle_version_incremente(self):
        self.client.force_login(self.gest)
        self.client.post(f'/documents/{self.doc.pk}/',
                         {'fichier': SimpleUploadedFile('b.pdf', b'%PDF-1.4 v2')})
        self.assertEqual(self.doc.versions.count(), 2)
        self.assertTrue(self.doc.versions.filter(numero_version='2.0').exists())

    def test_agent_ne_peut_pas_versionner(self):
        self.client.force_login(self.agent)
        r = self.client.post(f'/documents/{self.doc.pk}/',
                             {'fichier': SimpleUploadedFile('b.pdf', b'x')})
        self.assertEqual(r.status_code, 403)

    def test_nouvelle_version_relance_circuit_apres_renvoi(self):
        self.wf.statut = 'EN_CORRECTION'; self.wf.save()
        self.client.force_login(self.gest)
        self.client.post(f'/documents/{self.doc.pk}/',
                         {'fichier': SimpleUploadedFile('b.pdf', b'x')})
        self.wf.refresh_from_db(); self.doc.refresh_from_db()
        self.assertEqual(self.wf.statut, 'EN_COURS')
        self.assertEqual(self.doc.statut, 'EN_VALIDATION')


class SupervisionTest(BaseCase):
    def test_rapport_responsable(self):
        self.client.force_login(self.resp)
        r = self.client.get('/rapport/')
        self.assertEqual(r.status_code, 200)
        self.assertIn('MEI test', r.content.decode('utf-8'))

    def test_rapport_interdit_agent(self):
        self.client.force_login(self.agent)
        self.assertEqual(self.client.get('/rapport/').status_code, 403)

    def test_filtre_entite_tableau_de_bord(self):
        self.client.force_login(self.resp)
        r = self.client.get(f'/?entite={self.ci.pk}')
        self.assertEqual(r.context['stats']['total'], 0)
        r = self.client.get(f'/?entite={self.siege.pk}')
        self.assertEqual(r.context['stats']['total'], 1)


class ExtractionEtIndicateursTest(BaseCase):
    def test_checksum_calcule_au_depot(self):
        import hashlib
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.checksum, hashlib.sha256(b'%PDF-1.4 test').hexdigest())

    def test_delai_moyen_affiche(self):
        from datetime import timedelta
        from django.utils import timezone
        Workflow.objects.filter(pk=self.wf.pk).update(statut='APPROUVE', date_fin=timezone.now() + timedelta(days=2))
        self.client.login(username='resp', password='x')
        r = self.client.get('/')
        self.assertEqual(r.status_code, 200)
        self.assertAlmostEqual(r.context['stats']['delai_moyen'], 2.0, delta=0.1)

    def test_recherche_par_direction_emettrice(self):
        Document.objects.filter(pk=self.doc.pk).update(direction_emettrice='Direction Technique')
        self.client.login(username='resp', password='x')
        r = self.client.get('/documents/', {'q': 'Technique'})
        self.assertContains(r, 'MEI test')


class AdministrationTest(BaseCase):
    """UC-02 (comptes) et UC-10 (circuits) : interface réservée à l'Administrateur."""

    def _donnees_utilisateur(self, **kw):
        d = {'first_name': 'Awa', 'last_name': 'Sow', 'username': 'awa.sow', 'matricule': 'ASE-9',
             'email': 'awa@asecna.test', 'role': 'AGENT', 'entite': self.ci.pk, 'actif': 'on',
             'password1': 'Sigeda#2026x', 'password2': 'Sigeda#2026x'}
        d.update(kw)
        return d

    def test_acces_reserve_a_ladministrateur(self):
        for u in ('resp', 'gest', 'valid', 'agent'):
            self.client.login(username=u, password='x')
            for url in ('/administration/utilisateurs/', '/administration/circuits/',
                        '/administration/utilisateurs/nouveau/', '/administration/circuits/nouveau/'):
                self.assertEqual(self.client.get(url).status_code, 403, (u, url))
            self.client.logout()
        self.assertEqual(self.client.get('/administration/utilisateurs/').status_code, 302)

    def test_creation_compte_avec_profil_et_entite(self):
        self.client.login(username='adm', password='x')
        r = self.client.post('/administration/utilisateurs/nouveau/', self._donnees_utilisateur())
        self.assertEqual(r.status_code, 302)
        u = Utilisateur.objects.get(username='awa.sow')
        self.assertEqual((u.role, u.entite_id, u.is_active, u.actif), ('AGENT', self.ci.pk, True, True))
        self.assertTrue(u.check_password('Sigeda#2026x'))
        from workflows.models import JournalAudit
        self.assertTrue(JournalAudit.objects.filter(type_operation='ADMINISTRATION', objet_cible__contains='awa.sow').exists())

    def test_creation_refusee_matricule_en_double_ou_mot_de_passe_different(self):
        self.client.login(username='adm', password='x')
        r = self.client.post('/administration/utilisateurs/nouveau/', self._donnees_utilisateur(matricule='gest'))
        self.assertEqual(r.status_code, 200)
        r = self.client.post('/administration/utilisateurs/nouveau/', self._donnees_utilisateur(password2='autre'))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Utilisateur.objects.filter(username='awa.sow').exists())

    def test_modification_du_profil_sans_changer_le_mot_de_passe(self):
        self.client.login(username='adm', password='x')
        d = self._donnees_utilisateur(username='agent', matricule='agent', role='VALIDATEUR', password1='', password2='')
        r = self.client.post(f'/administration/utilisateurs/{self.agent.pk}/', d)
        self.assertEqual(r.status_code, 302)
        self.agent.refresh_from_db()
        self.assertEqual(self.agent.role, 'VALIDATEUR')
        self.assertTrue(self.agent.check_password('x'))

    def test_desactivation_bloque_la_connexion(self):
        self.client.login(username='adm', password='x')
        self.client.post(f'/administration/utilisateurs/{self.agent.pk}/activation/')
        self.agent.refresh_from_db()
        self.assertFalse(self.agent.actif)
        self.assertFalse(self.agent.is_active)
        self.client.logout()
        self.assertFalse(self.client.login(username='agent', password='x'))

    def test_administrateur_ne_peut_pas_se_desactiver_ni_se_degrader(self):
        self.client.login(username='adm', password='x')
        self.client.post(f'/administration/utilisateurs/{self.admin.pk}/activation/')
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.actif)
        d = self._donnees_utilisateur(username='adm', matricule='adm', role='AGENT', password1='', password2='')
        r = self.client.post(f'/administration/utilisateurs/{self.admin.pk}/', d)
        self.assertEqual(r.status_code, 200)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, 'ADMIN')

    def _donnees_circuit(self, **kw):
        d = {'nom': 'Circuit note', 'entite': self.siege.pk, 'type_document': 'MEI', 'delai_max': 4, 'actif': 'on',
             'etapes-TOTAL_FORMS': 2, 'etapes-INITIAL_FORMS': 0, 'etapes-MIN_NUM_FORMS': 0, 'etapes-MAX_NUM_FORMS': 1000,
             'etapes-0-ordre': '1', 'etapes-0-libelle': 'Instruction', 'etapes-0-type_etape': 'INSTRUCTION',
             'etapes-0-validateur': self.valid.pk, 'etapes-0-delai_jours': 2,
             'etapes-1-ordre': '', 'etapes-1-libelle': 'Approbation', 'etapes-1-type_etape': 'APPROBATION',
             'etapes-1-validateur': self.valid.pk, 'etapes-1-delai_jours': 1}
        d.update(kw)
        return d

    def test_creation_circuit_avec_etapes_numerotees_automatiquement(self):
        self.client.login(username='adm', password='x')
        r = self.client.post('/administration/circuits/nouveau/', self._donnees_circuit())
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['formset'].errors)
        c = CircuitValidation.objects.get(nom='Circuit note')
        self.assertEqual([(e.ordre, e.libelle) for e in c.etapes.all()], [(1, 'Instruction'), (2, 'Approbation')])

    def test_circuit_sans_etape_ou_ordres_en_double_refuse(self):
        self.client.login(username='adm', password='x')
        r = self.client.post('/administration/circuits/nouveau/', self._donnees_circuit(
            **{'etapes-0-libelle': '', 'etapes-0-type_etape': '', 'etapes-0-validateur': '', 'etapes-0-delai_jours': '',
               'etapes-0-ordre': '', 'etapes-1-libelle': '', 'etapes-1-type_etape': '', 'etapes-1-validateur': '',
               'etapes-1-delai_jours': ''}))
        self.assertEqual(r.status_code, 200)
        r = self.client.post('/administration/circuits/nouveau/', self._donnees_circuit(**{'etapes-1-ordre': '1'}))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(CircuitValidation.objects.filter(nom='Circuit note').exists())

    def test_validateur_doit_avoir_le_profil_validateur(self):
        self.client.login(username='adm', password='x')
        r = self.client.post('/administration/circuits/nouveau/', self._donnees_circuit(**{'etapes-0-validateur': self.agent.pk}))
        self.assertEqual(r.status_code, 200)

    def test_circuit_utilise_verrouille_mais_activation_possible(self):
        self.client.login(username='adm', password='x')
        circuit = self.wf.circuit
        r = self.client.get(f'/administration/circuits/{circuit.pk}/')
        self.assertTrue(r.context['verrouille'])
        d = {'nom': 'Renommé', 'entite': self.siege.pk, 'type_document': '', 'delai_max': 7, 'actif': 'on'}
        self.assertEqual(self.client.post(f'/administration/circuits/{circuit.pk}/', d).status_code, 302)
        circuit.refresh_from_db()
        self.assertEqual((circuit.nom, circuit.delai_max, circuit.etapes.count()), ('Renommé', 7, 1))
        self.client.post(f'/administration/circuits/{circuit.pk}/activation/')
        circuit.refresh_from_db()
        self.assertFalse(circuit.actif)

    def test_circuit_non_utilise_modifiable_avec_suppression_detape(self):
        self.client.login(username='adm', password='x')
        self.client.post('/administration/circuits/nouveau/', self._donnees_circuit())
        c = CircuitValidation.objects.get(nom='Circuit note')
        e1, e2 = list(c.etapes.all())
        d = self._donnees_circuit(**{
            'etapes-TOTAL_FORMS': 2, 'etapes-INITIAL_FORMS': 2,
            'etapes-0-id': e1.pk, 'etapes-0-circuit': c.pk, 'etapes-0-libelle': 'Instruction révisée',
            'etapes-1-id': e2.pk, 'etapes-1-circuit': c.pk, 'etapes-1-ordre': '2', 'etapes-1-DELETE': 'on'})
        r = self.client.post(f'/administration/circuits/{c.pk}/', d)
        self.assertEqual(r.status_code, 302, getattr(r, 'context', None) and r.context['formset'].errors)
        self.assertEqual([e.libelle for e in c.etapes.all()], ['Instruction révisée'])

    def test_pages_listes_et_formulaires_s_affichent(self):
        self.client.login(username='adm', password='x')
        for url in ('/administration/utilisateurs/', '/administration/utilisateurs/?role=AGENT&statut=actif&q=ag',
                    f'/administration/utilisateurs/{self.agent.pk}/', '/administration/utilisateurs/nouveau/',
                    '/administration/circuits/', '/administration/circuits/nouveau/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_menu_administration_sans_django_admin(self):
        self.client.login(username='adm', password='x')
        r = self.client.get('/')
        self.assertContains(r, '/administration/utilisateurs/')
        self.assertNotContains(r, 'Admin Django')
