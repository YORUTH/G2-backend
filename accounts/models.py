from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin, BaseUserManager
from django.db import models
from django.conf import settings
from django.utils import timezone
from datetime import datetime, time
from phonenumber_field.modelfields import PhoneNumberField
class UserManager(BaseUserManager):
    def create_user(self, phone_number, password=None, **extra_fields):
        if not phone_number:
            raise ValueError("Phone number is required")
        user = self.model(phone_number=phone_number, **extra_fields)
        user.set_password(password)  
        user.save(using=self._db)
        return user

    def create_superuser(self, phone_number, password=None, **extra_fields):
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        return self.create_user(phone_number, password, **extra_fields)

class User(AbstractBaseUser, PermissionsMixin):
    phone_number = PhoneNumberField(
        unique=True,
        region="ET",   
    )
    first_name = models.CharField(max_length=50)
    last_name = models.CharField(max_length=50)

    ROLE_CHOICES = (
        ("manager", "Manager"),
        ("receptionist", "Receptionist"),
        ("lockerreceptionist", "Locker Receptionist"),
        ("trainer", "Trainer"),
        ("member", "Member"),
        ("face_enroller", "Face Enroller"),
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False)

    objects = UserManager()

    USERNAME_FIELD = "phone_number"
    REQUIRED_FIELDS = ["first_name", "last_name", "role"]

    def __str__(self):
        return f"{self.first_name} {self.last_name} ({self.phone_number})"


class StaffAttendance(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="staff_attendance",
    )
    timestamp = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "staff_staffattendance"
        ordering = ["-timestamp"]

    def save(self, *args, **kwargs):
        if not self.pk:
            attendance_day = timezone.localtime(self.timestamp).date()
            day_start = timezone.make_aware(datetime.combine(attendance_day, time.min))
            day_end = timezone.make_aware(datetime.combine(attendance_day, time.max))
            existing = StaffAttendance.objects.filter(
                user=self.user,
                timestamp__gte=day_start,
                timestamp__lte=day_end,
            ).first()
            if existing:
                self.pk = existing.pk
                self.timestamp = existing.timestamp
                return
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.first_name} {self.user.last_name} - {self.timestamp}"


class StaffScannerIdentity(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="scanner_identity",
    )
    machine_user_id = models.CharField(max_length=50, unique=True, db_index=True)

    def __str__(self):
        return f"{self.user} (scanner ID {self.machine_user_id})"
