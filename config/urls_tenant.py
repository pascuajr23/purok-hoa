from django.contrib.auth.views import LogoutView
from django.urls import path

from core import accounts, desk, views

handler404 = "core.pages.not_found"
urlpatterns = [
    path("login/", accounts.login_view, name="login"),
    path("logout/", LogoutView.as_view(next_page="login"), name="logout"),
    path("forgot/", accounts.forgot, name="forgot"),
    path("set-password/<uidb64>/<token>/", accounts.SetPassword.as_view(), name="set_password"),
    path("", views.index, name="index"),
    path("home/", views.home, name="home"),
    path("m/<slug:key>/", views.record_list, name="list"),
    path("m/<slug:key>/new/", views.record_form, name="new"),
    path("m/<slug:key>/<int:pk>/", views.record_detail, name="detail"),
    path("m/<slug:key>/<int:pk>/edit/", views.record_form, name="edit"),
    path("m/<slug:key>/<int:pk>/delete/", views.record_delete, name="delete"),
    path("m/<slug:key>/<int:pk>/cancel/", views.record_cancel, name="cancel"),
    path("m/<slug:key>/<int:pk>/file/<slug:name>/", views.file_view, name="file"),
    path("polls/<int:pk>/vote/", views.vote, name="vote"),
    path("residents/<int:pk>/invite/", views.invite_resident, name="invite"),
    path("statement/<int:pk>/", views.statement, name="statement"),
    path("billing/run/", views.run_billing, name="run_billing"),
    path("delinquencies/", views.delinquencies, name="delinquencies"),
    path("reports/", views.reports, name="reports"),
    path("links/", views.links, name="links"),
    path("collect/", desk.collect, name="collect"),
    path("collect/<int:pk>/", desk.collect_unit, name="collect_unit"),
    path("route/", desk.route, name="route"),
    path("receipt/<int:pk>/", desk.receipt, name="receipt"),
    path("cash/", desk.cash, name="cash"),
    path("gate/", desk.gate, name="gate"),
    path("gate/<slug:code>/", desk.gate_pass, name="gate_pass"),
    path("inbox/", views.inbox, name="inbox"),
    path("team/", views.team, name="team"),
    path("team/new/", views.team_new),
    path("team/<int:pk>/", views.team_member, name="team_member"),
    path("settings/", views.org_settings, name="settings"),
    path("activity/", views.activity, name="activity"),
    path("import/", views.import_units, name="import"),
]
