"""
HTTP API视图：接收设备数据并转发到WebSocket
"""
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync
from collections import deque, defaultdict
import json
import logging

logger = logging.getLogger(__name__)

frame_cache = defaultdict(lambda: deque(maxlen=200))

VALID_TOKENS = {
    "dev_token_001": "mlu220-01",
    "dev_token_002": "mlu220-02",
}


@csrf_exempt
@require_http_methods(["POST"])
def ingest_frames(request):
    """接收设备推送的帧数据"""
    auth_header = request.headers.get('Authorization', '')
    if not auth_header.startswith('Bearer '):
        return JsonResponse({'error': 'Missing or invalid Authorization header'}, status=401)
    
    token = auth_header[7:]
    if token not in VALID_TOKENS:
        return JsonResponse({'error': 'Invalid token'}, status=401)
    
    expected_device = VALID_TOKENS[token]
    
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    
    channel_layer = get_channel_layer()
    
    if data.get('type') == 'resource_data':
        return handle_resource_data(data, expected_device, channel_layer)
    required_fields = ['ts', 'src', 'seq', 'channels']
    for field in required_fields:
        if field not in data:
            return JsonResponse({'error': f'Missing required field: {field}'}, status=400)
    
    device_id = data['src']
    if device_id != expected_device:
        return JsonResponse({'error': 'Device ID does not match token'}, status=403)
    channels = data.get('channels', [])
    if not isinstance(channels, list) or len(channels) != 8:
        return JsonResponse({'error': 'channels must be an array of 8 numbers'}, status=400)
    
    frame_cache[device_id].append(data)
    
    ws_message = {
        'type': 'frame_message',
        'payload': {
            'type': 'frame',
            'device': device_id,
            'ts': data['ts'],
            'seq': data['seq'],
            'channels': channels,
            'topology': data.get('topology', []),
            'compression_rate': data.get('compression_rate', 0.1 + __import__('random').random() * 0.8),
            'rem_data': data.get('rem_data'),
            'rem_enabled': data.get('rem_enabled', False),
        }
    }
    
    if channel_layer:
        async_to_sync(channel_layer.group_send)(f'frames_{device_id}', ws_message)
        async_to_sync(channel_layer.group_send)('frames_all', ws_message)
    
    logger.info(f'Received frame from {device_id}, seq={data["seq"]}')
    
    return JsonResponse({'ok': True})


def handle_resource_data(data, expected_device, channel_layer):
    """处理资源监控数据"""
    device_id = data.get('device_id', expected_device)
    
    ws_message = {
        'type': 'resource_message',
        'payload': {
            'type': 'resource_data',
            'device': device_id,
            'timestamp': data.get('timestamp'),
            'utilization': data.get('utilization', {}),
            'system_status': data.get('system_status', {}),
            'power': data.get('power', {}),
            'memory': data.get('memory', {}),
            'threads': data.get('threads', [])
        }
    }
    
    if channel_layer:
        async_to_sync(channel_layer.group_send)(f'frames_{device_id}', ws_message)
        async_to_sync(channel_layer.group_send)('frames_all', ws_message)
    
    logger.info(f'Received resource data from {device_id}')
    
    return JsonResponse({'ok': True})


@require_http_methods(["GET"])
def get_snapshot(request, device_id):
    """获取设备最近的帧数据快照"""
    frames = list(frame_cache.get(device_id, []))
    
    return JsonResponse({
        'ok': True,
        'device': device_id,
        'frames': frames,
        'count': len(frames)
    })


algorithm_states = {}


@csrf_exempt
@require_http_methods(["POST"])
def algorithm_control(request):
    """算法控制接口"""
    try:
        data = json.loads(request.body)
        algorithm = data.get('algorithm')
        action = data.get('action')
        
        if not algorithm or not action:
            return JsonResponse({'error': 'Missing algorithm or action'}, status=400)
        
        if action not in ['start', 'stop']:
            return JsonResponse({'error': 'Invalid action'}, status=400)
        
        algorithm_states[algorithm] = (action == 'start')
        logger.info(f'Algorithm {algorithm} {action}')
        
        return JsonResponse({
            'ok': True,
            'algorithm': algorithm,
            'action': action,
            'status': 'running' if action == 'start' else 'stopped'
        })
        
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    except Exception as e:
        logger.error(f'Algorithm control error: {e}')
        return JsonResponse({'error': str(e)}, status=500)
