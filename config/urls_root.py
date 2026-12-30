from django.urls import path

from core import accounts, platform

handler404 = "core.pages.not_found"
urlpatterns = [
    path("", accounts.landing, name="landing"),
    path("demo/", accounts.book_demo, name="demo"),
    path("demo/thanks/", accounts.demo_done, name="demo_done"),
    path("find/", accounts.find_org, name="find"),
    path("tls-check", accounts.tls_check),
    path("health", accounts.health),
    path("platform/", platform.orgs, name="platform"),
    path("platform/login/", platform.sign_in),
    path("platform/logout/", platform.sign_out),
    path("platform/orgs/new/", platform.org_new),
    path("platform/orgs/<int:pk>/", platform.org_detail, name="platform_org"),
    path("platform/requests/", platform.requests),
    path("platform/requests/<int:pk>/", platform.request_detail, name="platform_request"),
    path("platform/accounts/", platform.accounts),
    path("platform/accounts/<int:pk>/", platform.account, name="platform_account"),
]
