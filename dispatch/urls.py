from django.urls import path

from . import views

app_name = "dispatch"
urlpatterns = [
    path("", views.board, name="board"),
    path("sign-in/", views.sign_in, name="login"),
    path("sign-in/demo/", views.demo_sign_in, name="demo_login"),
    path("sign-out/", views.sign_out, name="logout"),
    path("work-orders/", views.jobs, name="jobs"),
    path("visits/", views.visits, name="visits"),
    path("work-orders/new/", views.new_job, name="new"),
    path("work-orders/<int:pk>/", views.detail, name="detail"),
    path("work-orders/<int:pk>/schedule/", views.schedule, name="schedule"),
    path("work-orders/<int:pk>/steps/<slug:action>/", views.move, name="move"),
]
