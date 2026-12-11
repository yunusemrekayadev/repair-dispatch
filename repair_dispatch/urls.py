from django.conf.urls.i18n import i18n_patterns
from django.urls import include, path
from django.views.generic import RedirectView

from dispatch.views import health

urlpatterns = [
    path("", RedirectView.as_view(url="/tr/", permanent=False)),
    path("healthz/", health, name="health"),
]
urlpatterns += i18n_patterns(path("", include("dispatch.urls")))
