from django.urls import path
from . import views, admin_views
urlpatterns = [
    path('', views.DashboardView.as_view(), name='dashboard'),
    path('login/', views.LoginView.as_view(), name='login'),
    path('logout/', views.LogoutView.as_view(), name='logout'),
    path('documents/', views.DocumentsView.as_view(), name='documents-list'),
    path('documents/deposer/', views.DeposerView.as_view(), name='deposer'),
    path('documents/<int:pk>/', views.DocumentDetailView.as_view(), name='document-detail'),
    path('workflows/', views.WorkflowsView.as_view(), name='workflows-list'),
    path('workflows/<int:pk>/', views.WorkflowDetailView.as_view(), name='workflow-detail'),
    path('rapport/', views.RapportView.as_view(), name='rapport'),
    path('administration/utilisateurs/', admin_views.UtilisateursView.as_view(), name='admin-utilisateurs'),
    path('administration/utilisateurs/nouveau/', admin_views.UtilisateurEditionView.as_view(), name='admin-utilisateur-nouveau'),
    path('administration/utilisateurs/<int:pk>/', admin_views.UtilisateurEditionView.as_view(), name='admin-utilisateur-edition'),
    path('administration/utilisateurs/<int:pk>/activation/', admin_views.UtilisateurActivationView.as_view(), name='admin-utilisateur-activation'),
    path('administration/circuits/', admin_views.CircuitsView.as_view(), name='admin-circuits'),
    path('administration/circuits/nouveau/', admin_views.CircuitEditionView.as_view(), name='admin-circuit-nouveau'),
    path('administration/circuits/<int:pk>/', admin_views.CircuitEditionView.as_view(), name='admin-circuit-edition'),
    path('administration/circuits/<int:pk>/activation/', admin_views.CircuitActivationView.as_view(), name='admin-circuit-activation'),
    path('api/dashboard/stats/', views.DashboardStatsAPI.as_view(), name='dashboard-stats'),
]
