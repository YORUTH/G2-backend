from django.urls import path
from .views import (
    MemberCreateView,
    TrainerUpdateMemberView,
    ListMembersView,
    MemberNameSearchView,
    MyProfileView,
    BarcodeCheckInView,
    FaceCheckInView,
    ScannerStatusProxyView,
    RecentCheckInsView,
    RecentRegistrationsView,
    MemberAttendanceCalendarView,
    ReceptionistUpcomingExpirationsView,
    MemberAttachImageView,
    DietplanListView,
    AssignLockerAPIView,
    LockerListAPIView,
    ReleaseLockerAPIView,
    LockerMemberSearchAPIView,
    NewPendingMemberCreateView,
    RenewalPendingMemberCreateView,
    PendingMemberListView,
    PendingMemberHistoryListView,
    ActivatePendingMemberView,
    InstantRenewalView,
    PackageTypesView,
    FaceEnrollmentListView,
    ToggleFaceEnrollmentView,
    AdmsScannerStatusProxyView,
    AdmsEventReceiveView,
)

urlpatterns = [

    # MEMBER MANAGEMENT
    path("create/", MemberCreateView.as_view(), name="member-create"),
    path("list/", ListMembersView.as_view(), name="members-list"),
    path("name-search/", MemberNameSearchView.as_view(), name="member-name-search"),
    path("<int:pk>/trainer-update/", TrainerUpdateMemberView.as_view(), name="member-trainer-update"),

    # MEMBER PROFILE
    path("me/", MyProfileView.as_view(), name="my-profile"),
    path("me/calendar/", MemberAttendanceCalendarView.as_view(), name="member-calendar"),

    # MEMBER IMAGE
    path("<int:pk>/attach-image/", MemberAttachImageView.as_view(), name="member-attach-image"),

    # CHECK-IN SYSTEM
    path("checkin/<str:barcode_number>/", BarcodeCheckInView.as_view(), name="barcode-checkin"),
    path("checkin/face/<str:machine_user_id>/", FaceCheckInView.as_view(), name="face-checkin"),
    path("scanner/status/", ScannerStatusProxyView.as_view(), name="scanner-status"),
    path("recent-checkins/", RecentCheckInsView.as_view(), name="recent-checkins"),

    # MEMBER ACTIVITY
    path("recent-registrations/", RecentRegistrationsView.as_view(), name="recent-registrations"),
    path("upcoming-expirations/", ReceptionistUpcomingExpirationsView.as_view(), name="upcoming-expirations"),

    # DIET PLANS
    path("dietplan/", DietplanListView.as_view(), name="dietplan-list"),

    # LOCKER SYSTEM
    path("lockers/", LockerListAPIView.as_view(), name="locker-list"),
    path("lockers/assign/", AssignLockerAPIView.as_view(), name="locker-assign"),
    path("lockers/release/", ReleaseLockerAPIView.as_view(), name="locker-release"),
    path("lockers/search-members/", LockerMemberSearchAPIView.as_view(), name="locker-search-members"),

    # PENDING MEMBERS
    path("pending/", PendingMemberListView.as_view(), name="pending-list"),
    path("pending/history/", PendingMemberHistoryListView.as_view(), name="pending-history-list"),
    path("pending/new/", NewPendingMemberCreateView.as_view(), name="pending-new-create"),
    path("update/<int:pk>/", InstantRenewalView.as_view(), name="instant-renewal"),
    path("pending/renewal/", RenewalPendingMemberCreateView.as_view(), name="pending-renewal-create"),
    path("pending/<int:pk>/activate/", ActivatePendingMemberView.as_view(), name="pending-activate"),

    # PACKAGE INFO
    path("package-types/", PackageTypesView.as_view(), name="package-types"),

    # FACE ENROLLMENT (SCANNER)
    path("enrollment-list/", FaceEnrollmentListView.as_view(), name="face-enrollment-list"),
    path("<int:pk>/toggle-enroll/", ToggleFaceEnrollmentView.as_view(), name="toggle-face-enroll"),

    # ADMS SCANNER STATUS
    path("adms/scanner/status/", AdmsScannerStatusProxyView.as_view(), name="adms-scanner-status"),
    path("scanner/adms-status/", AdmsScannerStatusProxyView.as_view(), name="adms-scanner-status"),

    # ADMS EVENT RECEIVE
    path("adms-event/", AdmsEventReceiveView.as_view(), name="adms-event-receive"),

]
