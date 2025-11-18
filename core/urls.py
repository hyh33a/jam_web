"""
API路由配置
"""
from django.urls import path
from . import views

app_name = 'core'

urlpatterns = [
    path('frames/ingest', views.ingest_frames, name='ingest_frames'),
    path('frames/snapshot/<str:device_id>/', views.get_snapshot, name='get_snapshot'),
    path('algorithm/control', views.algorithm_control, name='algorithm_control'),
]
