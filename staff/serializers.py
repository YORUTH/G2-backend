from rest_framework import serializers
from accounts.models import StaffScannerIdentity, User
from rest_framework import serializers
from .models import TrainerDietplan
from cloudinary.uploader import upload

class TrainerDietplanSerializer(serializers.ModelSerializer):
    items = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=False
    )
    image = serializers.ImageField(write_only=True, required=False)  # allow uploads

    class Meta:
        model = TrainerDietplan
        fields = ["id", "title", "description", "items", "image_url", "image"]
        read_only_fields = ["image_url"]

    def create(self, validated_data):
        image_file = validated_data.pop("image", None)
        instance = TrainerDietplan.objects.create(**validated_data)

        if image_file:
            result = upload(
                image_file,
                folder="diet_images",
                public_id=f"dietplan_{instance.id}",
                overwrite=True
            )
            instance.image_url = result.get("secure_url")
            instance.save(update_fields=["image_url"])

        return instance
class StaffSerializer(serializers.ModelSerializer):
    machine_user_id = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    class Meta:
        model = User
        fields = ["id", "phone_number", "first_name", "last_name", "role", "machine_user_id", "password"]
        extra_kwargs = {"password": {"write_only": True}}

    def validate_machine_user_id(self, value):
        if value in (None, ""):
            return value
        if not value.isdigit() or int(value) < 10000:
            raise serializers.ValidationError("Worker scanner IDs must be numeric and at least 10000.")
        return value

    def create(self, validated_data):
        password = validated_data.pop("password")
        machine_user_id = validated_data.pop("machine_user_id", None)
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        if not machine_user_id:
            machine_user_id = str(10000 + user.id)
        if machine_user_id:
            StaffScannerIdentity.objects.create(user=user, machine_user_id=machine_user_id)
        return user

    def to_representation(self, instance):
        data = super().to_representation(instance)
        identity = getattr(instance, "scanner_identity", None)
        data["machine_user_id"] = identity.machine_user_id if identity else None
        return data
