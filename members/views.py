import json

from django.conf import settings
from rest_framework import generics, permissions
from rest_framework.permissions import AllowAny
from rest_framework.renderers import JSONRenderer
from .models import ADMSReceiverStatus, LockerAssignment, PACKAGE_DURATION, MemberProfile
from .serializers import MemberCreateSerializer, TrainerUpdateSerializer, MemberReadSerializer, FaceEnrollmentMemberSerializer
from accounts.permissions import IsManagerOrReceptionist, IsTrainer, IsMember, CanViewMemberDetail, CanViewMembersList, IsFaceEnroller
from rest_framework.response import Response
from rest_framework import status
from django.db.models import Count, F, ExpressionWrapper, fields, Q
from django.db.models.functions import Greatest
from django.db import connection, ProgrammingError
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework.filters import OrderingFilter
from rest_framework.views import APIView
from .serializers import CheckInSerializer
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from .models import CheckIn
from calendar import monthrange
from .serializers import RecentCheckInSerializer
from datetime import timedelta, datetime
from .filters import MemberProfileFilter
from rest_framework.pagination import PageNumberPagination
from .serializers import MemberImageAttachSerializer, MemberReadSerializer, enroll_on_zk_device
from django.contrib.auth import get_user_model
from django.conf import settings
from accounts.models import StaffAttendance, StaffScannerIdentity

User = get_user_model()


class MemberListPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 30


class CheckInPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 30


from staff.models import TrainerDietplan
from staff.serializers import TrainerDietplanSerializer


class DietplanListView(generics.ListAPIView):
    queryset = TrainerDietplan.objects.all()
    serializer_class = TrainerDietplanSerializer


class TrainerUpdateMemberView(generics.RetrieveUpdateAPIView):
    queryset = MemberProfile.objects.all()
    serializer_class = TrainerUpdateSerializer
    permission_classes = [IsTrainer]
    http_method_names = ["get", "patch"]


class MemberCreateView(generics.CreateAPIView):
    queryset = MemberProfile.objects.all()
    serializer_class = MemberCreateSerializer
    permission_classes = [IsManagerOrReceptionist]
    http_method_names = ["post"]

    def get(self, request, *args, **kwargs):
        return Response(
            {"detail": "Use POST to create members"},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )


class ListMembersView(generics.ListAPIView):
    serializer_class = MemberReadSerializer
    permission_classes = [CanViewMembersList]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    http_method_names = ["get"]
    filterset_class = MemberProfileFilter
    filterset_fields = ["id", "phone_number", "first_name", "last_name", "barcode", "package_type", "start_date", "end_date"]
    ordering_fields = ["id", "start_date", "end_date", "left_days"]
    ordering = ["-id"]
    pagination_class = MemberListPagination

    def get_queryset(self):
        now = timezone.now()

        queryset = MemberProfile.objects.all()

        search_term = self.request.query_params.get("search", "").strip()
        if search_term:
            queryset = self.apply_fuzzy_search(queryset, search_term)

        queryset = queryset.annotate(
            left_days=ExpressionWrapper(
                F("end_date") - now,
                output_field=fields.DurationField(),
            )
        )

        return queryset

    def apply_fuzzy_search(self, queryset, term):
        if not term:
            return queryset

        term_date = parse_date(term)
        if not term_date:
            for fmt in ["%d/%m/%Y", "%d-%m-%Y", "%m/%d/%Y", "%m-%d-%Y"]:
                try:
                    term_date = datetime.strptime(term, fmt).date()
                    break
                except ValueError:
                    continue

        if term_date:
            return queryset.filter(start_date__date=term_date).order_by("-id")

        # If pure numeric search, filter by ID or phone
        if term.isdigit():
            return queryset.filter(Q(id=int(term[:18])) | Q(user__phone_number__icontains=term)).order_by("-id")

        return match_name(queryset, term, include_phone=True).order_by("-id")


def match_name(queryset, term, include_phone=False):
    """Every typed word must appear somewhere in the first or last name."""
    words = term.split()[:4]
    by_name = Q()
    for word in words:
        by_name &= Q(user__first_name__icontains=word) | Q(user__last_name__icontains=word)
    if include_phone:
        by_name |= Q(user__phone_number__icontains=term)
    return queryset.filter(by_name)


class MemberNameSearchView(APIView):
    """Fast name lookup for the check-in desk: one query, only the fields shown."""

    permission_classes = [IsManagerOrReceptionist]

    def get(self, request):
        term = request.query_params.get("q", "").strip()
        if len(term) < 2:
            return Response([])
        rows = (
            match_name(MemberProfile.objects.all(), term)
            .order_by("user__first_name", "user__last_name", "id")
            .values(
                "id", "barcode", "image_url", "end_date",
                "user__first_name", "user__last_name",
                "user__phone_number", "user__is_active",
            )[:10]
        )
        today = timezone.now().date()
        return Response([{
            "id": row["id"],
            "barcode": row["barcode"],
            "image_url": row["image_url"],
            "first_name": row["user__first_name"],
            "last_name": row["user__last_name"],
            "phone_number": str(row["user__phone_number"] or ""),
            "is_active": row["user__is_active"],
            "left_days": max((row["end_date"].date() - today).days, 0),
        } for row in rows])


class MyProfileView(generics.RetrieveAPIView):
    serializer_class = MemberReadSerializer
    permission_classes = [CanViewMemberDetail]
    http_method_names = ["get"]

    def get_object(self):
        return self.request.user.profile


def find_member_for_checkin(identifier):
    """
    Finds a member for check-in by:
    1. machine_user_id (ZKTeco SenseFace 2A scanner PIN)
    2. MemberProfile ID (if numeric)
    3. barcode
    """
    ident = str(identifier).strip()
    if not ident:
        return None
    # 1. Match machine_user_id
    member = MemberProfile.objects.select_related("user").filter(machine_user_id=ident).first()
    if member:
        return member
    # 2. Match ID if numeric
    if ident.isdigit():
        member = MemberProfile.objects.select_related("user").filter(id=int(ident)).first()
        if member:
            return member
    # 3. Match barcode
    member = MemberProfile.objects.select_related("user").filter(barcode=ident).first()
    if member:
        return member
    return None


class BarcodeCheckInView(APIView):

    permission_classes = [IsManagerOrReceptionist]

    def post(self, request, barcode_number):
        member = find_member_for_checkin(barcode_number)
        if not member:
            return Response({"valid": False, "message": f"Member not found for '{barcode_number}'."}, status=404)

        now = timezone.now()
        if member.end_date < now and member.user.is_active:
            member.user.is_active = False
            member.user.save(update_fields=["is_active"])

        if not member.user.is_active:
            return Response({
                "valid": False,
                "member": member.user.first_name,
                "message": f"Membership expired on {member.end_date.strftime('%Y-%m-%d %H:%M:%S')}.",
            }, status=403)

        # Prevent duplicate daily check-in
        from datetime import datetime, time
        today = timezone.localdate()
        start_of_day = timezone.make_aware(datetime.combine(today, time.min))
        end_of_day = timezone.make_aware(datetime.combine(today, time.max))

        existing_checkin = CheckIn.objects.filter(
            member=member,
            timestamp__gte=start_of_day,
            timestamp__lte=end_of_day
        ).order_by('-timestamp').first()

        if existing_checkin:
            return Response({
                "valid": True,
                "duplicate": True,
                "member": member.user.first_name,
                "package_type": member.package_type,
                "end_date": member.end_date,
                "message": f"{member.user.first_name} {member.user.last_name} has already checked in today.",
                "checkin": CheckInSerializer(existing_checkin).data
            }, status=200)

        checkin = CheckIn.objects.create(member=member)
        member.refresh_from_db()

        return Response({
            "valid": True,
            "duplicate": False,
            "member": member.user.first_name,
            "package_type": member.package_type,
            "end_date": member.end_date,
            "message": "Check-in successful!",
            "checkin": CheckInSerializer(checkin).data
        }, status=200)


import time as pytime

# Module-level cache for live scanner status reported by zk_server.py
_latest_scanner_status = {
    "ping_ok": False,
    "device_ip": "192.168.1.201",
    "pc_ip": "192.168.1.200",
    "last_seen": 0,
    "devices": {},
    "logs": [],
    "events": [],
}


class FaceCheckInView(APIView):
    """Check-in directly triggered by ZKTeco SenseFace 2A scanner PIN.
    Accepts either JWT auth (web app) or X-Device-Key header (zk_server.py)."""

    permission_classes = [AllowAny]

    def _is_authorized(self, request):
        # Allow authenticated managers/receptionists
        if request.user and request.user.is_authenticated:
            if request.user.role in ("manager", "receptionist", "lockerreceptionist"):
                return True
        # Allow device API key from zk_server.py
        device_key = request.headers.get("X-Device-Key", "")
        expected_key = getattr(settings, "ZK_DEVICE_API_KEY", "") or "g2gym_zk_secret_2026"
        if device_key and expected_key and device_key == expected_key:
            return True
        return False

    def post(self, request, machine_user_id):
        if not self._is_authorized(request):
            return Response({"detail": "Authentication required."}, status=403)

        staff_user = User.objects.filter(
            machine_user_id=str(machine_user_id).strip(),
            role__in=["receptionist", "trainer"],
        ).first()
        if staff_user:
            from staff.models import StaffAttendance
            from datetime import datetime as dt, time as dt_time

            now = timezone.now()
            today = timezone.localdate()
            start = timezone.make_aware(dt.combine(today, dt_time.min))
            end = timezone.make_aware(dt.combine(today, dt_time.max))
            existing = StaffAttendance.objects.filter(
                user=staff_user,
                timestamp__gte=start,
                timestamp__lte=end,
            ).first()
            if existing:
                attendance = existing
                duplicate = True
            else:
                attendance = StaffAttendance.objects.create(user=staff_user, timestamp=now)
                duplicate = False

            return Response({
                "valid": True,
                "duplicate": duplicate,
                "staff": f"{staff_user.first_name} {staff_user.last_name}".strip(),
                "role": staff_user.role,
                "message": "Staff attendance recorded via face scanner." if not duplicate else "Staff has already recorded attendance today.",
                "attendance_id": attendance.id,
            }, status=200)

        member = find_member_for_checkin(machine_user_id)
        if not member:
            return Response({
                "valid": False,
                "message": f"No member found attached to Machine User ID {machine_user_id}."
            }, status=404)

        now = timezone.now()
        if member.end_date < now and member.user.is_active:
            member.user.is_active = False
            member.user.save(update_fields=["is_active"])

        if not member.user.is_active:
            return Response({
                "valid": False,
                "member": member.user.first_name,
                "member_profile": MemberReadSerializer(member).data,
                "message": f"Membership expired on {member.end_date.strftime('%Y-%m-%d %H:%M:%S')}.",
            }, status=403)

        # Prevent duplicate daily check-in
        from datetime import datetime as dt, time as dt_time
        today = timezone.localdate()
        start_of_day = timezone.make_aware(dt.combine(today, dt_time.min))
        end_of_day = timezone.make_aware(dt.combine(today, dt_time.max))

        existing_checkin = CheckIn.objects.filter(
            member=member,
            timestamp__gte=start_of_day,
            timestamp__lte=end_of_day
        ).order_by('-timestamp').first()

        if existing_checkin:
            # If created within the last 15 seconds (e.g. pushed by zk_server.py bridge right now),
            # return as success rather than duplicate warning so UI displays the check-in card
            age_seconds = (now - existing_checkin.timestamp).total_seconds()
            if age_seconds < 15:
                return Response({
                    "valid": True,
                    "duplicate": False,
                    "member": member.user.first_name,
                    "package_type": member.package_type,
                    "end_date": member.end_date,
                    "message": "Check-in successful via SenseFace 2A scanner!",
                    "checkin": CheckInSerializer(existing_checkin).data
                }, status=200)

            return Response({
                "valid": True,
                "duplicate": True,
                "member": member.user.first_name,
                "package_type": member.package_type,
                "end_date": member.end_date,
                "message": f"{member.user.first_name} {member.user.last_name} has already checked in today.",
                "checkin": CheckInSerializer(existing_checkin).data
            }, status=200)

        checkin = CheckIn.objects.create(member=member)
        member.refresh_from_db()

        return Response({
            "valid": True,
            "duplicate": False,
            "member": member.user.first_name,
            "package_type": member.package_type,
            "end_date": member.end_date,
            "message": "Check-in successful via SenseFace 2A scanner!",
            "checkin": CheckInSerializer(checkin).data
        }, status=200)


class ScannerStatusProxyView(APIView):
    """Proxy live device status from local zk_server.py so web clients can poll securely.
    Supports GET (web app polling) and POST (heartbeat reported by zk_server.py bridge)."""

    permission_classes = [AllowAny]

    def _is_device_authorized(self, request):
        if request.user and request.user.is_authenticated:
            return True
        device_key = request.headers.get("X-Device-Key", "")
        expected_key = getattr(settings, "ZK_DEVICE_API_KEY", "") or "g2gym_zk_secret_2026"
        return bool(device_key and expected_key and device_key == expected_key)

    def post(self, request):
        """Heartbeat reported by zk_server.py running as a background service on the gym PC."""
        if not self._is_device_authorized(request):
            return Response({"detail": "Authentication required."}, status=403)
        data = request.data
        if not isinstance(data, dict):
            return Response({"error": "Invalid format"}, status=400)

        data["last_seen"] = pytime.time()
        global _latest_scanner_status
        _latest_scanner_status = data
        try:
            from django.core.cache import cache
            cache.set("zk_scanner_status_cache", data, timeout=60)
        except Exception:
            pass
        return Response({"ok": True})

    def get(self, request):
        import urllib.request
        import json

        now = pytime.time()
        cached = None
        try:
            from django.core.cache import cache
            cached = cache.get("zk_scanner_status_cache")
        except Exception:
            pass
        if not cached:
            global _latest_scanner_status
            cached = _latest_scanner_status

        last_seen = cached.get("last_seen", 0) if cached else 0

        # 1. If we have a fresh cloud heartbeat (< 45s) from zk_server.py, return it
        if cached and (now - last_seen) < 45 and (cached.get("ping_ok") or cached.get("devices") or cached.get("logs")):
            events = cached.get("events", [])
            for ev in events:
                pin = str(ev.get("pin", "")).strip()
                if not ev.get("name") and pin:
                    member = find_member_for_checkin(pin)
                    if member:
                        ev["name"] = f"{member.user.first_name} {member.user.last_name}".strip()
                display_name = f" ({ev['name']})" if ev.get("name") else ""
                ev["message"] = f"User {pin}{display_name} enrolled successfully"
            return Response(cached, status=200)

        # 2. Local fallback: If backend and zk_server are running on the same local PC
        try:
            req = urllib.request.Request("http://localhost:8088/api/status")
            with urllib.request.urlopen(req, timeout=1.2) as resp:
                data = json.loads(resp.read().decode())
                events = data.get("events", [])
                for ev in events:
                    pin = str(ev.get("pin", "")).strip()
                    if not ev.get("name") and pin:
                        member = find_member_for_checkin(pin)
                        if member:
                            ev["name"] = f"{member.user.first_name} {member.user.last_name}".strip()
                    display_name = f" ({ev['name']})" if ev.get("name") else ""
                    ev["message"] = f"User {pin}{display_name} enrolled successfully"
                return Response(data, status=200)
        except Exception:
            pass

        # 3. Offline status
        return Response({
            "ping_ok": False,
            "device_ip": cached.get("device_ip", "192.168.1.201") if cached else "192.168.1.201",
            "pc_ip": cached.get("pc_ip", "192.168.1.200") if cached else "192.168.1.200",
            "error": "SenseFace 2A scanner offline or bridge not reporting",
            "last_heartbeat": last_seen,
            "devices": {},
            "logs": [],
            "events": []
        }, status=200)



class AdmsScannerStatusProxyView(APIView):
    """Accept status snapshots from the gym receiver and serve them to the UI."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        device_key = request.headers.get("X-Device-Key", "")
        expected_key = getattr(settings, "ZK_DEVICE_API_KEY", "") or "g2gym_zk_secret_2026"
        if not device_key or device_key != expected_key:
            return Response({"detail": "Invalid device key."}, status=403)

        if not isinstance(request.data, dict):
            return Response({"detail": "A JSON object is required."}, status=400)

        ADMSReceiverStatus.objects.update_or_create(
            key="default",
            defaults={"payload": request.data},
        )
        return Response({"ok": True}, status=200)

    def get(self, request):
        status_record = ADMSReceiverStatus.objects.filter(key="default").first()
        if not status_record:
            return Response({
                "ping_ok": False,
                "device_connected": False,
                "source": "adms_receiver",
                "error": "No ADMS scan received yet.",
                "logs": [],
                "events": [],
            }, status=200)

        data = dict(status_record.payload or {})
        data["ping_ok"] = True
        data["device_connected"] = True
        data["source"] = "adms_receiver"
        data["error"] = None
        data["status_received_at"] = status_record.received_at.isoformat()
        data["logs"] = (data.get("logs") or [])[:ADMS_LOG_LIMIT]
        data.setdefault("events", [])
        return Response(data, status=200)


class RecentCheckInsView(generics.ListAPIView):
    serializer_class = RecentCheckInSerializer
    pagination_class = CheckInPagination
    http_method_names = ["get"]

    def get_queryset(self):
        now = timezone.now()
        queryset = CheckIn.objects.select_related("member", "member__user")

        date_param = self.request.query_params.get("date")
        month_param = self.request.query_params.get("month")
        year_param = self.request.query_params.get("year")
        range_param = self.request.query_params.get("range", "day")
        order_param = self.request.query_params.get("order", "desc")

        if date_param:
            parsed_date = parse_date(date_param)
            if parsed_date:
                queryset = queryset.filter(timestamp__date=parsed_date)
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

            if not month_param and not year_param:
                if range_param == "month":
                    time_threshold = now - timedelta(days=30)
                else:
                    time_threshold = now - timedelta(hours=24)
                queryset = queryset.filter(timestamp__gte=time_threshold)

        order_by = "timestamp" if order_param == "asc" else "-timestamp"
        return queryset.order_by(order_by)

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        page = self.paginate_queryset(queryset)
        serializer = self.get_serializer(page, many=True)
        counts = MemberProfile.objects.aggregate(
            active=Count("id", filter=Q(user__is_active=True)),
            inactive=Count("id", filter=Q(user__is_active=False)),
        )

        return self.get_paginated_response({
            "checkins": serializer.data,
            "active_members": counts["active"],
            "inactive_members": counts["inactive"],
        })


class RecentRegistrationsView(generics.ListAPIView):
    serializer_class = MemberReadSerializer
    pagination_class = CheckInPagination
    http_method_names = ["get"]

    def get_queryset(self):
        now = timezone.now()
        range_param = self.request.query_params.get("range", "day")
        order_param = self.request.query_params.get("order", "desc")

        if range_param == "month":
            time_threshold = now - timedelta(days=30)
        elif range_param == "week":
            time_threshold = now - timedelta(7)
        else:
            time_threshold = now - timedelta(hours=24)

        order_by = "start_date" if order_param == "asc" else "-start_date"
        return MemberProfile.objects.filter(start_date__gte=time_threshold).order_by(order_by)

    def list(self, request, *args, **kwargs):
        queryset = self.get_queryset()
        data = [
            {
                "firstname": member.user.first_name,
                "barcode": member.barcode,
                "package_type": member.package_type,
                "is_active": member.user.is_active,
            }
            for member in queryset
        ]
        return Response(data)


class MemberAttendanceCalendarView(generics.GenericAPIView):
    permission_classes = [IsMember]
    http_method_names = ["get"]

    def get(self, request):
        user = request.user
        member_profile = user.profile
        month = int(request.query_params.get("month", timezone.now().month))
        year = int(request.query_params.get("year", timezone.now().year))
        start_date = datetime(year, month, 1)
        last_day = monthrange(year, month)[1]
        end_date = datetime(year, month, last_day, 23, 59, 59)

        checkins = CheckIn.objects.filter(
            member=member_profile,
            timestamp__range=(start_date, end_date)
        )
        attended_days = {c.timestamp.day for c in checkins}
        days_status = []
        for day in range(1, last_day + 1):
            day_date = datetime(year, month, day)
            days_status.append({
                "day": day,
                "date": day_date.strftime("%Y-%m-%d"),
                "attended": day in attended_days,
            })

        return Response({
            "member": f"{user.first_name} {user.last_name}",
            "month": start_date.strftime("%B"),
            "year": year,
            "total_attended_days": len(attended_days),
            "days": days_status,
        })


class ReceptionistUpcomingExpirationsView(generics.GenericAPIView):
    permission_classes = [IsManagerOrReceptionist]
    http_method_names = ["get"]

    def get(self, request):
        today = timezone.now().date()
        upcoming_date = today + timedelta(days=5)
        upcoming_expirations = MemberProfile.objects.filter(
            end_date__gte=today, end_date__lte=upcoming_date
        ).order_by("end_date")

        members_data = []
        for member in upcoming_expirations:
            days_left = (member.end_date.date() - today).days if member.end_date else None
            members_data.append({
                "id": member.id,
                "name": f"{member.user.first_name} {member.user.last_name}",
                "first_name": member.user.first_name,
                "last_name": member.user.last_name,
                "phone_number": str(member.user.phone_number),
                "phone": str(member.user.phone_number),
                "image_url": member.image_url,
                "end_date": member.end_date,
                "days_left": days_left,
                "left_days": days_left,
                "barcode": member.barcode,
            })

        return Response({
            "count": len(members_data),
            "members_expiring_soon": members_data,
        })


class MemberAttachImageView(generics.UpdateAPIView):
    queryset = MemberProfile.objects.all()
    serializer_class = MemberImageAttachSerializer
    permission_classes = [IsManagerOrReceptionist]
    http_method_names = ["put"]
    lookup_field = "pk"


from .serializers import LockerAssignSerializer
from .models import Locker, LockerAssignment, cleanup_locker_assignments
from .serializers import LockerListSerializer
from django.db.models import Prefetch


class AssignLockerAPIView(APIView):
    permission_classes = [IsManagerOrReceptionist]

    def post(self, request):
        serializer = LockerAssignSerializer(data=request.data)
        if serializer.is_valid():
            assignment = serializer.save()
            return Response(
                {
                    "message": "Locker assigned successfully.",
                    "locker_number": assignment.locker.locker_number,
                    "member_id": assignment.member.id,
                    "expires_at": assignment.expires_at,
                },
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LockerListAPIView(APIView):
    permission_classes = [IsManagerOrReceptionist]

    def get(self, request):
        now = timezone.now()
        gender = request.query_params.get("gender")

        if gender not in ("male", "female", "all"):
            return Response(
                {"detail": "Query param 'gender' is required (male, female, or all)."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        cleanup_locker_assignments(now)

        # Include both active AND expired assignments so the frontend
        # can show expired lockers with a "Re-assign" button.
        if gender == "all":
            assignment_qs = LockerAssignment.objects.filter(
                status__in=("active", "expired"),
            ).exclude(
                Q(member__gender__isnull=True) | Q(member__gender__exact="")
            ).select_related("member__user").order_by("-assigned_at")
        else:
            assignment_qs = LockerAssignment.objects.filter(
                status__in=("active", "expired"),
                member__gender=gender,
            ).select_related("member__user").order_by("-assigned_at")

        lockers = Locker.objects.prefetch_related(
            Prefetch(
                "assignments",
                queryset=assignment_qs,
                to_attr="gender_assignments",
            )
        ).order_by("locker_number")

        if gender == "all":
            expanded_data = []
            for locker in lockers:
                assignments = getattr(locker, "gender_assignments", [])
                if not assignments:
                    expanded_data.append({
                        "locker_number": locker.locker_number,
                        "gender": "all",
                        "status": "available",
                        "member_id": None,
                        "member_name": None,
                        "member_phone": None,
                        "expires_at": None,
                        "days_left": None,
                    })
                else:
                    for a in assignments:
                        u = a.member.user
                        parts = [p.strip() for p in (u.first_name or "", u.last_name or "") if p and p.strip()]
                        name = " ".join(parts) if parts else None
                        
                        days_left = None
                        if a.status == "active":
                            delta = a.expires_at.date() - now.date()
                            days_left = max(delta.days, 0)
                            
                        expanded_data.append({
                            "locker_number": locker.locker_number,
                            "gender": a.member.gender,
                            "status": a.status,
                            "member_id": a.member.id,
                            "member_name": name,
                            "member_phone": str(u.phone_number) if u.phone_number else None,
                            "expires_at": a.expires_at,
                            "days_left": days_left,
                        })
            return Response(expanded_data, status=status.HTTP_200_OK)
        else:
            serializer = LockerListSerializer(
                lockers, many=True, context={"gender": gender, "now": now}
            )
            return Response(serializer.data, status=status.HTTP_200_OK)


class ReleaseLockerAPIView(APIView):
    """Manually release an expired locker assignment."""
    permission_classes = [IsManagerOrReceptionist]

    def post(self, request):
        locker_number = request.data.get("locker_number")
        if not locker_number:
            return Response(
                {"detail": "locker_number is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        deleted, _ = LockerAssignment.objects.filter(
            locker__locker_number=locker_number,
            status="expired",
        ).delete()

        if deleted == 0:
            return Response(
                {"detail": "No expired assignment found for this locker."},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(
            {"message": f"Locker {locker_number} released successfully."},
            status=status.HTTP_200_OK,
        )


class LockerMemberSearchAPIView(APIView):
    """Lightweight endpoint for searching members when assigning lockers."""
    permission_classes = [IsManagerOrReceptionist]

    def get(self, request):
        term = request.query_params.get("search", "").strip()
        if not term:
            return Response({"results": []})

        terms = term.split()
        queryset = MemberProfile.objects.select_related("user")

        for t in terms:
            queryset = queryset.filter(
                Q(user__first_name__icontains=t) | 
                Q(user__last_name__icontains=t)
            )

        results = []
        for member in queryset[:20]:
            results.append({
                "id": member.id,
                "first_name": member.user.first_name,
                "last_name": member.user.last_name,
                "phone_number": str(member.user.phone_number) if member.user.phone_number else None,
            })

        return Response({"results": results})


from .models import PendingMember, PendingMemberHistory
from .serializers import NewPendingMemberSerializer, RenewalPendingSerializer, PendingMemberSerializer
from django.db import transaction
from django.shortcuts import get_object_or_404


class NewPendingMemberCreateView(generics.CreateAPIView):
    queryset = PendingMember.objects.all()
    serializer_class = NewPendingMemberSerializer
    permission_classes = [IsManagerOrReceptionist]

    def perform_create(self, serializer):
        serializer.save(recorded_by=self.request.user)


class RenewalPendingMemberCreateView(APIView):
    permission_classes = [IsManagerOrReceptionist]

    def post(self, request):
        serializer = RenewalPendingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        member = MemberProfile.objects.get(
            pk=serializer.validated_data["member_id"]
        )

        pending = PendingMember.objects.create(
            first_name=member.user.first_name,
            last_name=member.user.last_name,
            phone_number=str(member.user.phone_number),
            weight=member.weight,
            height=member.height,
            gender=member.gender,
            age=member.age,
            package_type=serializer.validated_data["package_type"],
            wants_boxing=serializer.validated_data.get("wants_boxing", False),
            discount_amount=serializer.validated_data.get("discount_amount", 0),
            password=member.user.password,
            pending_type="renewal",
            recorded_by=request.user,
            activated_profile=member,
            machine_user_id=member.machine_user_id,
        )

        return Response(
            {"message": "Renewal pending recorded", "pending_id": pending.id},
            status=status.HTTP_201_CREATED,
        )


class InstantRenewalView(APIView):
    permission_classes = [IsManagerOrReceptionist]

    def put(self, request, pk):
        return self._renew(request, pk)

    def post(self, request, pk):
        return self._renew(request, pk)

    def _renew(self, request, pk):
        member = get_object_or_404(MemberProfile, pk=pk)
        now = timezone.now()

        if member.user.is_active and member.end_date and member.end_date > now:
            return Response(
                {"detail": "Member still has an active membership."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        package_type = request.data.get("package_type")
        if not package_type or package_type not in PACKAGE_DURATION:
            return Response(
                {"detail": "Invalid or missing package_type."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if package_type.endswith("_women") and member.gender != "female":
            return Response(
                {"detail": "Women package types are only allowed for female members."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        months = PACKAGE_DURATION[package_type]
        wants_boxing = request.data.get("wants_boxing", False)
        discount_amount = int(request.data.get("discount_amount", 0))
        
        member.start_date = now
        member.end_date = now + timedelta(days=30 * months)
        member.package_type = package_type
        member.is_renewal = True
        member.has_boxing = wants_boxing
        if wants_boxing:
            member.boxing_expires_at = now + timedelta(days=30)
        else:
            member.boxing_expires_at = None
        member.payment_recorded_at = now
        member.discount_amount = discount_amount
        member.user.is_active = True
        member.user.save(update_fields=["is_active"])
        member.save(update_fields=["start_date", "end_date", "package_type", "is_renewal", "payment_recorded_at", "has_boxing", "boxing_expires_at", "discount_amount"])

        return Response({"message": "Membership renewed instantly"})


class ActivatePendingMemberView(APIView):
    permission_classes = [IsManagerOrReceptionist]

    @transaction.atomic
    def post(self, request, pk):
        pending = get_object_or_404(PendingMember, pk=pk)

        if pending.status == "activated":
            return Response(
                {"detail": "This pending member has already been activated."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        now = timezone.now()
        activated_profile = None

        if pending.pending_type == "new":
            user = User.objects.create(
                phone_number=pending.phone_number,
                first_name=pending.first_name,
                last_name=pending.last_name,
                role="member",
            )
            user.password = pending.password
            user.save(update_fields=["password"])

            activated_profile = MemberProfile.objects.create(
                user=user,
                package_type=pending.package_type,
                start_date=now,
                end_date=now + timedelta(days=30 * PACKAGE_DURATION[pending.package_type]),
                is_renewal=False,
                payment_recorded_at=pending.recorded_at,
                weight=pending.weight or 0.0,
                height=pending.height or 0.0,
                age=pending.age or 0,
                gender=pending.gender,
                has_boxing=pending.wants_boxing,
                boxing_expires_at=now + timedelta(days=30) if pending.wants_boxing else None,
                discount_amount=pending.discount_amount,
                machine_user_id=pending.machine_user_id,
            )
            if not activated_profile.machine_user_id:
                activated_profile.machine_user_id = str(activated_profile.id)
                activated_profile.save(update_fields=["machine_user_id"])


        elif pending.pending_type == "renewal":
            member = get_object_or_404(
                MemberProfile,
                user__phone_number=pending.phone_number,
            )

            if member.user.is_active:
                return Response(
                    {
                        "detail": (
                            "Member's current membership has not yet expired. "
                            "Activation is not allowed until it does."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            member.start_date = now
            member.end_date = now + timedelta(days=30 * PACKAGE_DURATION[pending.package_type])
            member.package_type = pending.package_type
            member.is_renewal = True
            member.payment_recorded_at = pending.recorded_at
            if pending.weight:
                member.weight = pending.weight
            if pending.height:
                member.height = pending.height
            if pending.age:
                member.age = pending.age
            if pending.gender:
                member.gender = pending.gender
            member.user.is_active = True
            member.has_boxing = pending.wants_boxing
            if pending.wants_boxing:
                member.boxing_expires_at = now + timedelta(days=30)
            else:
                member.boxing_expires_at = None
            member.discount_amount = pending.discount_amount
            member.user.save(update_fields=["is_active"])
            member.save(update_fields=[
                "start_date", "end_date", "package_type", "is_renewal", "payment_recorded_at",
                "weight", "height", "age", "gender", "has_boxing", "boxing_expires_at", "discount_amount"
            ])
            activated_profile = member

        PendingMemberHistory.objects.create(
            first_name=pending.first_name,
            last_name=pending.last_name,
            phone_number=pending.phone_number,
            weight=pending.weight,
            height=pending.height,
            gender=pending.gender,
            age=pending.age,
            package_type=pending.package_type,
            wants_boxing=pending.wants_boxing,
            discount_amount=pending.discount_amount,
            pending_type=pending.pending_type,
            activation_mode=pending.activation_mode,
            recorded_by=pending.recorded_by,
            activated_profile=activated_profile,
            recorded_at=pending.recorded_at,
            activated_at=now,
            machine_user_id=pending.machine_user_id,
        )

        if activated_profile and activated_profile.machine_user_id:
            import threading
            threading.Thread(
                target=enroll_on_zk_device,
                args=(
                    activated_profile.machine_user_id,
                    f"{activated_profile.user.first_name} {activated_profile.user.last_name}"
                ),
                daemon=True
            ).start()

        pending.delete()

        return Response({"message": "Member activated"})


class PendingMemberListView(generics.ListAPIView):
    serializer_class = PendingMemberSerializer
    permission_classes = [IsManagerOrReceptionist]
    pagination_class = None

    def get_queryset(self):
        return PendingMember.objects.filter(status="pending").order_by("-recorded_at")


class PendingMemberHistoryListView(APIView):
    permission_classes = [IsManagerOrReceptionist]

    def get(self, request):
        phone = request.query_params.get("phone_number")
        pending_type = request.query_params.get("pending_type")

        queryset = PendingMemberHistory.objects.select_related(
            "recorded_by", "activated_profile__user"
        ).order_by("-activated_at")

        if phone:
            queryset = queryset.filter(phone_number=phone)
        if pending_type in ("new", "renewal"):
            queryset = queryset.filter(pending_type=pending_type)

        data = [
            {
                "id": row.id,
                "first_name": row.first_name,
                "last_name": row.last_name,
                "phone_number": row.phone_number,
                "pending_type": row.pending_type,
                "wants_boxing": row.wants_boxing,
                "discount_amount": row.discount_amount,
                "activation_mode": row.activation_mode,
                "package_type": row.package_type,
                "recorded_at": row.recorded_at,
                "activated_at": row.activated_at,
                "recorded_by": (
                    f"{row.recorded_by.first_name} {row.recorded_by.last_name}".strip()
                    if row.recorded_by
                    else None
                ),
                "activated_member_id": row.activated_profile_id,
            }
            for row in queryset
        ]
        return Response(data, status=status.HTTP_200_OK)


class PackageTypesView(APIView):

    permission_classes = [IsManagerOrReceptionist]

    def get(self, request):

        from .constants import PACKAGE_PRICES
        from .models import PACKAGE_CHOICES, PACKAGE_DURATION

        packages = []
        for key, label in PACKAGE_CHOICES:
            packages.append({
                "key": key,
                "label": label,
                "duration_months": PACKAGE_DURATION.get(key),
                "price": PACKAGE_PRICES.get(key),
            })

        return Response(packages)


class FaceEnrollmentListView(APIView):
    """
    List members for face enrollment.
    Supports search by:
      - phone number
      - member ID / machine PIN / barcode
      - full name, first name, last name
    """
    permission_classes = [IsFaceEnroller]

    def get(self, request):
        from .models import ADDIS_TZ
        query = request.query_params.get("search", "").strip()
        status_filter = request.query_params.get("status", "all").strip().lower()

        queryset = MemberProfile.objects.select_related("user").order_by("-id")

        if query:
            q_filter = (
                Q(user__first_name__icontains=query)
                | Q(user__last_name__icontains=query)
                | Q(user__phone_number__icontains=query)
                | Q(machine_user_id__icontains=query)
                | Q(barcode__icontains=query)
            )
            if query.isdigit():
                q_filter |= Q(id=int(query))
            queryset = queryset.filter(q_filter)

        if status_filter == "enrolled":
            queryset = queryset.filter(is_face_enrolled=True)
        elif status_filter == "pending":
            queryset = queryset.filter(is_face_enrolled=False)

        # Total enrolled today (Africa/Addis_Ababa timezone)
        now_addis = timezone.now().astimezone(ADDIS_TZ)
        today_date = now_addis.date()
        start_of_day = timezone.make_aware(datetime.combine(today_date, datetime.min.time()), ADDIS_TZ)
        end_of_day = timezone.make_aware(datetime.combine(today_date, datetime.max.time()), ADDIS_TZ)

        enrolled_today_count = MemberProfile.objects.filter(
            is_face_enrolled=True,
            face_enrolled_at__range=(start_of_day, end_of_day)
        ).count()

        total_count = queryset.count()
        # Return first 100 matching records
        results = queryset[:100]
        serializer = FaceEnrollmentMemberSerializer(results, many=True)

        return Response({
            "total_count": total_count,
            "enrolled_today": enrolled_today_count,
            "results": serializer.data,
        }, status=status.HTTP_200_OK)


class ToggleFaceEnrollmentView(APIView):
    """
    Mark member as enrolled in face scanner.
    Pure marker in DB as requested — does not trigger /api/enroll.
    """
    permission_classes = [IsFaceEnroller]

    def post(self, request, pk):
        try:
            profile = MemberProfile.objects.select_related("user").get(pk=pk)
        except MemberProfile.DoesNotExist:
            return Response({"error": "Member not found."}, status=status.HTTP_404_NOT_FOUND)

        if "enrolled" in request.data:
            target_status = bool(request.data.get("enrolled"))
        else:
            target_status = not profile.is_face_enrolled

        profile.is_face_enrolled = target_status
        if target_status:
            profile.face_enrolled_at = timezone.now()
        else:
            profile.face_enrolled_at = None

        profile.save(update_fields=["is_face_enrolled", "face_enrolled_at"])

        return Response({
            "success": True,
            "id": profile.id,
            "full_name": f"{profile.user.first_name} {profile.user.last_name}".strip(),
            "is_face_enrolled": profile.is_face_enrolled,
            "face_enrolled_at": profile.face_enrolled_at,
            "message": f"Member marked as {'enrolled' if profile.is_face_enrolled else 'pending enrollment'}"
        }, status=status.HTTP_200_OK)


ADMS_LOG_LIMIT = 10


def find_member_by_scanner_id(user_id):
    """The scanner PIN is MemberProfile.id. Load that row and its related data."""
    ident = str(user_id).strip()
    if not ident.isdigit() or int(ident) <= 0:
        return None
    return (
        MemberProfile.objects.select_related("user")
        .filter(id=int(ident))
        .first()
    )


def parse_adms_timestamp(timestamp_text):
    event_timestamp = parse_datetime(str(timestamp_text).strip())
    if event_timestamp is None:
        event_timestamp = timezone.make_aware(
            datetime.strptime(str(timestamp_text).strip(), "%Y-%m-%d %H:%M:%S")
        )
    elif timezone.is_naive(event_timestamp):
        event_timestamp = timezone.make_aware(event_timestamp)
    return event_timestamp


def adms_member_profile(member, now):
    """Only the fields the check-in screen shows, to keep the status payload small."""
    locker_number = (
        LockerAssignment.objects.filter(member=member, status="active", expires_at__gt=now)
        .values_list("locker__locker_number", flat=True)
        .first()
    )
    return {
        "id": member.id,
        "first_name": member.user.first_name,
        "last_name": member.user.last_name,
        "phone_number": str(member.user.phone_number or ""),
        "gender": member.gender,
        "package_type": member.package_type,
        "barcode": member.barcode,
        "image_url": member.image_url,
        "is_active": member.user.is_active,
        "left_days": max((member.end_date.date() - now.date()).days, 0),
        "end_date": member.end_date,
        "expired": member.end_date < now,
        "locker_number": locker_number,
    }


def publish_adms_live_scan(user_id, timestamp_text, response_body, api_status, http_status):
    """Store the latest ADMS JSON result so the check-in UI can display it immediately."""
    record, _ = ADMSReceiverStatus.objects.get_or_create(
        key="default",
        defaults={"payload": {}},
    )
    payload = dict(record.payload or {})
    logs = list(payload.get("logs") or [])
    try:
        next_id = int(logs[0].get("id") or 0) + 1 if logs else 1
    except (TypeError, ValueError, AttributeError):
        next_id = len(logs) + 1
    rendered = json.loads(JSONRenderer().render(response_body).decode("utf-8"))
    logs.insert(0, {
        "id": next_id,
        "sn": "adms",
        "pin": str(user_id),
        "time": timestamp_text,
        "type": "checkin",
        "status": api_status,
        "api_status": api_status,
        "api_http_status": http_status,
        "api_response": json.dumps(rendered),
        "api_error": None if api_status == "sent" else rendered.get("message"),
    })
    payload.update({
        "ping_ok": True,
        "device_connected": True,
        "source": "adms_receiver",
        "error": None,
        "last_device_seen": timezone.now().isoformat(),
        "logs": logs[:ADMS_LOG_LIMIT],
        "events": payload.get("events") or [],
    })
    record.payload = payload
    record.save(update_fields=["payload", "received_at"])
    return rendered


class AdmsEventReceiveView(APIView):
    """Accept {user_id, timestamp} from adms_receiver.py and resolve the ID table."""

    authentication_classes = []
    permission_classes = [AllowAny]
    staff_scanner_id_min = 10000

    def _respond(self, user_id, timestamp_text, body, http_status, api_status="sent"):
        publish_adms_live_scan(user_id, timestamp_text, body, api_status, http_status)
        return Response(body, status=http_status)

    def post(self, request):
        user_id = str(request.data.get("user_id", "")).strip()
        timestamp_text = str(request.data.get("timestamp", "")).strip()

        if not user_id or not timestamp_text:
            return Response({
                "valid": False,
                "message": "user_id and timestamp are required.",
            }, status=400)

        try:
            event_timestamp = parse_adms_timestamp(timestamp_text)
        except (TypeError, ValueError):
            return Response({
                "valid": False,
                "message": "Invalid timestamp format.",
            }, status=400)

        try:
            is_staff_scanner_id = int(user_id) >= self.staff_scanner_id_min
        except ValueError:
            is_staff_scanner_id = False

        if is_staff_scanner_id:
            try:
                staff_identity = StaffScannerIdentity.objects.select_related("user").filter(
                    machine_user_id=user_id,
                    user__role__in=["receptionist", "trainer"],
                    user__is_active=True,
                ).first()
            except ProgrammingError:
                return Response({
                    "valid": False,
                    "message": "Staff scanner table is not ready; apply pending database migrations.",
                }, status=503)
            if not staff_identity:
                return Response({
                    "valid": False,
                    "message": f"No staff account found for scanner ID {user_id}.",
                }, status=404)

            staff_day = timezone.localtime(event_timestamp).date()
            day_start = timezone.make_aware(datetime.combine(staff_day, datetime.min.time()))
            day_end = timezone.make_aware(datetime.combine(staff_day, datetime.max.time()))
            attendance = StaffAttendance.objects.filter(
                user=staff_identity.user,
                timestamp__gte=day_start,
                timestamp__lte=day_end,
            ).first()
            duplicate = attendance is not None
            if not attendance:
                attendance = StaffAttendance.objects.create(
                    user=staff_identity.user,
                    timestamp=event_timestamp,
                )
            staff_name = f"{staff_identity.user.first_name} {staff_identity.user.last_name}".strip()
            return self._respond(user_id, timestamp_text, {
                "valid": True,
                "duplicate": duplicate,
                "staff": staff_name,
                "staff_name": staff_name,
                "role": staff_identity.user.role,
                "timestamp": attendance.timestamp,
                "message": (
                    "Staff attendance already recorded today."
                    if duplicate
                    else "Staff attendance recorded."
                ),
            }, 200 if duplicate else 201)

        member = find_member_by_scanner_id(user_id)
        if not member:
            return Response({
                "valid": False,
                "message": f"No member found for member id {user_id}.",
            }, status=404)

        now = timezone.now()
        is_expired = member.end_date < now
        if is_expired and member.user.is_active:
            member.user.is_active = False
            member.user.save(update_fields=["is_active"])

        member_profile = adms_member_profile(member, now)
        if not member.user.is_active and not is_expired:
            return self._respond(user_id, timestamp_text, {
                "valid": False,
                "member": member.user.first_name,
                "member_profile": member_profile,
                "message": f"Membership expired on {member.end_date.strftime('%Y-%m-%d %H:%M:%S')}.",
            }, 403, api_status="rejected")

        event_day = timezone.localtime(event_timestamp).date()
        day_start = timezone.make_aware(datetime.combine(event_day, datetime.min.time()))
        day_end = timezone.make_aware(datetime.combine(event_day, datetime.max.time()))
        existing_checkin = CheckIn.objects.filter(
            member=member,
            timestamp__gte=day_start,
            timestamp__lte=day_end,
        ).order_by("-timestamp").values("id", "timestamp").first()

        if existing_checkin:
            return self._respond(user_id, timestamp_text, {
                "valid": True,
                "duplicate": True,
                "expired": is_expired,
                "member": member.user.first_name,
                "member_profile": member_profile,
                "message": (
                    f"Membership expired. {member.user.first_name} {member.user.last_name} "
                    "has already checked in today."
                    if is_expired
                    else f"{member.user.first_name} {member.user.last_name} has already checked in today."
                ),
                "checkin": existing_checkin,
            }, 200)

        # bulk_create skips CheckIn.save(), which would repeat the same-day query above.
        checkin = CheckIn.objects.bulk_create(
            [CheckIn(member=member, timestamp=event_timestamp)]
        )[0]
        return self._respond(user_id, timestamp_text, {
            "valid": True,
            "duplicate": False,
            "expired": is_expired,
            "member": member.user.first_name,
            "member_profile": member_profile,
            "message": (
                "Membership expired. Check-in recorded."
                if is_expired
                else "Check-in successful."
            ),
            "checkin": {"id": checkin.id, "timestamp": checkin.timestamp},
        }, 201)

