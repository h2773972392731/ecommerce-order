from django.contrib.auth import views as auth
from django.urls import path

from orders import views, workflow_views as workflow

urlpatterns = [
    path("", views.order_list, name="orders"),
    path("orders/new/", views.order_create, name="order_create"),
    path("orders/<uuid:order_no>/", views.order_detail, name="order_detail"),
    path(
        "orders/<uuid:order_no>/cancel/",
        views.order_cancel,
        name="order_cancel",
    ),
    path("history/", views.history_list, name="history"),
    path("products/", views.product_list, name="products"),
    path("products/options/", views.product_options, name="product_options"),
    path(
        "history/<str:order_no>/", views.history_detail, name="history_detail"
    ),
    path("assistant/", views.assistant, name="assistant"),
    path("exceptions/", workflow.case_list, name="workflow_list"),
    path(
        "exceptions/login/",
        auth.LoginView.as_view(template_name="workflow/login.html"),
        name="workflow_login",
    ),
    path(
        "exceptions/logout/", auth.LogoutView.as_view(),
        name="workflow_logout",
    ),
    path(
        "exceptions/<uuid:case_id>/", workflow.case_detail,
        name="workflow_detail",
    ),
    path(
        "exceptions/<uuid:case_id>/retry/", workflow.retry_analysis,
        name="workflow_retry",
    ),
    path(
        "exceptions/<uuid:case_id>/investigate/", workflow.investigate,
        name="workflow_investigate",
    ),
    path(
        "exceptions/<uuid:case_id>/submit/", workflow.submit_review,
        name="workflow_submit",
    ),
    path(
        "exceptions/<uuid:case_id>/review/", workflow.decide_review,
        name="workflow_review",
    ),
    path("health/live/", views.live, name="live"),
    path("health/ready/", views.ready, name="ready"),
]
