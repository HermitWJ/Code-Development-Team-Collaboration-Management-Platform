from django.urls import path

from apps.accounts.views import (
    AdminKeyDetailView,
    InviteDetailView,
    LoginView,
    LogoutView,
    MeView,
    RegisterView,
    RegistrationOptionsView,
    SendCodeView,
)

urlpatterns = [
    path("login/", LoginView.as_view(), name="auth-login"),
    path("me/", MeView.as_view(), name="auth-me"),
    path("logout/", LogoutView.as_view(), name="auth-logout"),
    # 注册：能力探测、邮箱验证码、邀请链接
    path(
        "register/options/",
        RegistrationOptionsView.as_view(),
        name="auth-register-options",
    ),
    path("register/send-code/", SendCodeView.as_view(), name="auth-register-send-code"),
    path("register/", RegisterView.as_view(), name="auth-register"),
    path(
        "register/invite/<str:token>/",
        InviteDetailView.as_view(),
        name="auth-register-invite",
    ),
    path(
        "register/admin-key/<str:token>/",
        AdminKeyDetailView.as_view(),
        name="auth-register-admin-key",
    ),
]
