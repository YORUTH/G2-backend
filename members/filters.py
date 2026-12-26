import django_filters
from datetime import timedelta
from django.db.models import Q
from django.utils import timezone

from .models import MemberProfile


class MemberProfileFilter(django_filters.FilterSet):
    active = django_filters.BooleanFilter(method="filter_active")
    first_name = django_filters.CharFilter(field_name="user__first_name", lookup_expr="icontains")
    last_name = django_filters.CharFilter(field_name="user__last_name", lookup_expr="icontains")
    left_days = django_filters.NumberFilter(method="filter_left_days")
    has_boxing = django_filters.BooleanFilter(field_name="has_boxing")
    boxing_active = django_filters.BooleanFilter(method="filter_boxing_active")

    class Meta:
        model = MemberProfile
        fields = [
            "active",
            "package_type",
            "start_date",
            "end_date",
            "barcode",
            "user__phone_number",
            "user__first_name",
            "user__last_name",
            "left_days",
            "has_boxing",
            "boxing_active",
        ]

    def filter_active(self, queryset, name, value):
        # Expired = deactivated, or no days left (end date is today or earlier).
        tomorrow = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        current = Q(user__is_active=True, end_date__gte=tomorrow)
        return queryset.filter(current) if value else queryset.exclude(current)

    def filter_left_days(self, queryset, name, value):
        # Match members whose end_date is <= `value` days from today
        try:
            days = int(value)
        except (TypeError, ValueError):
            return queryset.none()

        today = timezone.now().date()
        target_date = today + timedelta(days=days)
        return queryset.filter(end_date__date__lte=target_date)

    def filter_boxing_active(self, queryset, name, value):
        if value:
            return queryset.filter(boxing_expires_at__gt=timezone.now())
        return queryset


