from django import template

register = template.Library()


@register.filter
def get_key(value, key):
    return value.get(key, key)


@register.filter
def localized(obj, key):
    from django.utils.translation import get_language

    if get_language() == "tr":
        translated = getattr(obj, key + "_tr", "")
        if translated:
            return translated
    return getattr(obj, key, "")
