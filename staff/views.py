from rest_framework import generics, status
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from rest_framework.views import APIView
from accounts.permissions import IsManager,IsTrainer
from accounts.models import User
from .serializers import StaffSerializer
from rest_framework import status
from .models import TrainerDietplan, StaffAttendance
from .serializers import TrainerDietplanSerializer
from django_filters.rest_framework import DjangoFilterBackend
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, BasePermission
from datetime import timedelta, datetime, time
import secrets
from django.conf import settings

class TrainerDietplanView(generics.CreateAPIView):
    queryset = TrainerDietplan.objects.all()
    serializer_class = TrainerDietplanSerializer
    permission_classes = [IsTrainer]

class StaffCreateView(generics.CreateAPIView):
    queryset = User.objects.exclude(role="member")  
    serializer_class = StaffSerializer
    permission_classes = [IsManager]

    def perform_create(self, serializer):
        role = serializer.validated_data.get("role")

        if role == "member" or role == "manager":
            raise ValueError("You cannot create members or managers.")

        serializer.save()
class StaffListView(generics.ListAPIView):
    queryset = User.objects.exclude(role__in=["member", "manager"])
    serializer_class = StaffSerializer
    permission_classes = [IsManager]

class StaffDeleteView(generics.DestroyAPIView):
    queryset = User.objects.all()
    permission_classes = [IsManager]

    def destroy(self, request, *args, **kwargs):
        user = get_object_or_404(User, pk=kwargs["pk"])

        if user.role in ["member", "manager"]:
            return Response(
                {"detail": "You can only delete receptionists or trainers."},
                status=status.HTTP_403_FORBIDDEN,
            )

        user.delete()
        return Response({"detail": "Staff account deleted."}, status=status.HTTP_204_NO_CONTENT)
class TrainerDietplanDeleteView(generics.DestroyAPIView):
    queryset = TrainerDietplan.objects.all()
    serializer_class = TrainerDietplanSerializer
    permission_classes = [IsTrainer]

class StaffAttendancePagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class StaffAttendanceDevicePermission(BasePermission):
    def has_permission(self, request, view):
        expected_key = getattr(settings, "ZK_DEVICE_API_KEY", "")
        authorization = request.headers.get("Authorization", "")
        supplied_key = authorization.removeprefix("Bearer ").strip()
        return bool(expected_key and secrets.compare_digest(supplied_key, expected_key))


class StaffAttendanceView(generics.ListAPIView):
    pagination_class = StaffAttendancePagination
    http_method_names = ["get", "post"]

    def initialize_request(self, request, *args, **kwargs):
        # ADMS sends the device key as a Bearer value, not a JWT. Skip JWT
        # authentication for device POSTs; manager GETs retain normal auth.
        self.authentication_classes = [] if request.method == "POST" else self.authentication_classes
        return super().initialize_request(request, *args, **kwargs)

    def get_queryset(self):
        queryset = StaffAttendance.objects.select_related("user").filter(
            user__role__in=["receptionist", "trainer"]
        )
        date_param = self.request.query_params.get("date")
        month_param = self.request.query_params.get("month")
        year_param = self.request.query_params.get("year")

        if date_param:
            parsed = parse_date(date_param)
            if parsed:
                queryset = queryset.filter(timestamp__date=parsed)
        else:
            if year_param:
                try:
                    queryset = queryset.filter(timestamp__year=int(year_param))
                except (TypeError, ValueError):
                    pass
            if month_param:
                try:
                    month = int(month_param)
                    if 1 <= month <= 12:
                        queryset = queryset.filter(timestamp__month=month)
                except (TypeError, ValueError):
                    pass

        return queryset.order_by("-timestamp")

    def list(self, request, *args, **kwargs):
        page = self.paginate_queryset(self.get_queryset())
        records = []
        for attendance in page:
            records.append({
                "id": attendance.id,
                "staff_name": f"{attendance.user.first_name} {attendance.user.last_name}".strip(),
                "role": attendance.user.role,
                "machine_user_id": attendance.user.machine_user_id,
                "timestamp": attendance.timestamp,
            })
        return self.get_paginated_response(records)

    def get_permissions(self):
        if self.request.method == "POST":
            return [StaffAttendanceDevicePermission()]
        return [IsManager()]

    def post(self, request, *args, **kwargs):
        user_id = str(request.data.get("user_id", "")).strip()
        timestamp_text = str(request.data.get("timestamp", "")).strip()
        if not user_id or not timestamp_text:
            return Response({"valid": False, "message": "user_id and timestamp are required."}, status=status.HTTP_400_BAD_REQUEST)

        staff_user = User.objects.filter(machine_user_id=user_id, role__in=["receptionist", "trainer"], is_active=True).first()
        if not staff_user:
            return Response({"valid": False, "message": f"No active Receptionist or Trainer found for scanner ID {user_id}."}, status=status.HTTP_404_NOT_FOUND)

        event_timestamp = parse_datetime(timestamp_text)
        if event_timestamp is None:
            try:
                event_timestamp = timezone.make_aware(datetime.strptime(timestamp_text, "%Y-%m-%d %H:%M:%S"))
            except ValueError:
                return Response({"valid": False, "message": "Invalid timestamp format."}, status=status.HTTP_400_BAD_REQUEST)
        elif timezone.is_naive(event_timestamp):
            event_timestamp = timezone.make_aware(event_timestamp)

        attendance_day = timezone.localtime(event_timestamp).date()
        day_start = timezone.make_aware(datetime.combine(attendance_day, time.min))
        day_end = timezone.make_aware(datetime.combine(attendance_day, time.max))
        attendance = StaffAttendance.objects.filter(user=staff_user, timestamp__gte=day_start, timestamp__lte=day_end).first()
        duplicate = attendance is not None
        if not attendance:
            attendance = StaffAttendance.objects.create(user=staff_user, timestamp=event_timestamp)

        return Response({"valid": True, "duplicate": duplicate, "attendance_id": attendance.id, "staff_name": f"{staff_user.first_name} {staff_user.last_name}".strip(), "role": staff_user.role, "timestamp": attendance.timestamp}, status=status.HTTP_200_OK if duplicate else status.HTTP_201_CREATED)