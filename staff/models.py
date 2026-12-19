from django.db import models
from cloudinary.uploader import upload
from django.conf import settings
from django.utils import timezone
from datetime import datetime, time

class TrainerDietplan(models.Model):
    title = models.CharField(max_length=50)
    image = models.ImageField(upload_to='diet_images/', blank=True, null=True)
    description = models.TextField()
    items = models.JSONField(default=list)  # <= super simple
    image_url = models.URLField(blank=True, null=True)

    def __str__(self):
        return self.title

class StaffAttendance(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="staff_attendance")
    timestamp = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-timestamp"]

    def save(self, *args, **kwargs):
        if not self.pk:
            today = timezone.localdate(self.timestamp)
            start = timezone.make_aware(datetime.combine(today, time.min))
            end = timezone.make_aware(datetime.combine(today, time.max))
            existing = StaffAttendance.objects.filter(
                user=self.user,
                timestamp__gte=start,
                timestamp__lte=end,
            ).first()
            if existing:
                self.pk = existing.pk
                self.timestamp = existing.timestamp
                return
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.user.first_name} {self.user.last_name} - {self.timestamp}"