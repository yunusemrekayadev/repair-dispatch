from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from django.views.decorators.cache import never_cache

DISPATCHER = "dispatcher"
TECHNICIAN = "technician"
ROLE_GROUPS = {DISPATCHER: "Dispatchers", TECHNICIAN: "Technicians"}


def role_for(user):
    if not user.is_authenticated or not user.is_active:
        return None
    groups = set(user.groups.filter(name__in=ROLE_GROUPS.values()).values_list("name", flat=True))
    roles = [role for role, name in ROLE_GROUPS.items() if name in groups]
    return roles[0] if len(roles) == 1 else None


def workspace(role=None):
    def decorate(view):
        @never_cache
        @wraps(view)
        def protected(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), reverse("dispatch:login"))
            request.repair_role = role_for(request.user)
            if not request.repair_role or (role and request.repair_role != role):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return protected

    return decorate
