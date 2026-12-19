from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="panel_home"),
    path("questions/", views.questions, name="panel_questions"),
    path("questions/new/", views.question_edit, name="panel_question_new"),
    path("questions/<int:pk>/", views.question_edit, name="panel_question_edit"),
    path("questions/<int:pk>/delete/", views.question_delete, name="panel_question_delete"),
    path("content/<str:kind>/", views.content_list, name="panel_content"),
    path("content/<str:kind>/new/", views.content_edit, name="panel_content_new"),
    path("content/<str:kind>/<int:pk>/", views.content_edit, name="panel_content_edit"),
    path("content/<str:kind>/<int:pk>/delete/", views.content_delete, name="panel_content_delete"),
    path("users/", views.users, name="panel_users"),
    path("students/", views.students, name="panel_students"),
    path("students/admit/", views.admit_student, name="panel_admit"),
    path("students/<int:pk>/", views.student_detail, name="panel_student"),
    path("fees/", views.fee_dues, name="panel_fees"),
    path("fees/collect/", views.fee_collect, name="panel_collect"),
    path("fees/collect/<int:pk>/", views.fee_collect_student, name="panel_collect_student"),
    path("fees/payment/<int:pk>/", views.fee_payment_edit, name="panel_payment_edit"),
    path("fees/log/", views.fee_log, name="panel_fee_log"),
    path("fees/receipt/<int:pk>/", views.fee_receipt, name="panel_receipt"),
    path("marks/", views.assessments, name="panel_assessments"),
    path("marks/new/", views.assessment_edit, name="panel_assessment_new"),
    path("marks/<int:pk>/", views.marks_entry, name="panel_marks"),
    path("marks/<int:pk>/edit/", views.assessment_edit, name="panel_assessment_edit"),
    path("pricing/", views.pricing, name="panel_pricing"),
    path("payments/", views.payments, name="panel_payments"),
    path("payments/<int:pk>/receipt/", views.payment_proof, name="panel_payment_proof"),
    path("users/new/", views.user_edit, name="panel_user_new"),
    path("users/<int:pk>/", views.user_edit, name="panel_user_edit"),
]
