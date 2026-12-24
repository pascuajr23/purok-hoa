from django.contrib import admin
from django.urls import path

from core import accounts

admin.site.site_header = admin.site.site_title = "Platform owner"
urlpatterns = [
    path("", accounts.landing, name="landing"),
    path("demo/", accounts.book_demo, name="demo"),
    path("demo/thanks/", accounts.demo_done, name="demo_done"),
    path("find/", accounts.find_org, name="find"),
    path("tls-check", accounts.tls_check),
    path("platform/", admin.site.urls),
]
