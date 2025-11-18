"""
WebSocket消费者：处理WebSocket连接和数据推送
"""
import json
import logging
from channels.generic.websocket import AsyncWebsocketConsumer

logger = logging.getLogger(__name__)


class FrameConsumer(AsyncWebsocketConsumer):
    """WebSocket消费者：推送帧数据给前端"""
    
    async def connect(self):
        """处理客户端连接"""
        self.device_id = self.scope['url_route']['kwargs'].get('device_id', 'all')
        self.group_name = f'frames_{self.device_id}'
        
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()
        
        logger.info(f'WebSocket connected: device={self.device_id}, channel={self.channel_name}')
        
        await self.send(text_data=json.dumps({
            'type': 'connected',
            'device': self.device_id,
            'message': f'Connected to device stream: {self.device_id}'
        }))
    
    async def disconnect(self, close_code):
        """处理客户端断开"""
        await self.channel_layer.group_discard(
            self.group_name,
            self.channel_name
        )
        
        logger.info(f'WebSocket disconnected: device={self.device_id}, code={close_code}')
    
    async def receive(self, text_data):
        """处理来自前端的消息"""
        try:
            data = json.loads(text_data)
            op = data.get('op')
            
            if op == 'snapshot':
                from .views import frame_cache
                
                cached_frames = list(frame_cache.get(self.device_id, []))
                snapshot_frames = []
                for frame_data in cached_frames[-10:]:
                    snapshot_frames.append({
                        'type': 'frame',
                        'device': frame_data.get('src', self.device_id),
                        'ts': frame_data.get('ts'),
                        'seq': frame_data.get('seq'),
                        'channels': frame_data.get('channels', []),
                        'topology': frame_data.get('topology', []),
                        'compression_rate': frame_data.get('compression_rate', 0.1),
                        'rem_data': frame_data.get('rem_data'),
                        'rem_enabled': frame_data.get('rem_enabled', False),
                    })
                
                await self.send(text_data=json.dumps({
                    'type': 'snapshot_response',
                    'frames': snapshot_frames
                }))
                
                logger.info(f'Sent snapshot to {self.device_id}: {len(snapshot_frames)} frames')
            
            elif op == 'ping':
                await self.send(text_data=json.dumps({
                    'type': 'pong',
                    'timestamp': data.get('timestamp')
                }))
        
        except json.JSONDecodeError:
            logger.error(f'Invalid JSON from client: {text_data}')
        except Exception as e:
            logger.error(f'Error processing client message: {e}')
    
    async def frame_message(self, event):
        """接收Channel Layer的帧数据并推送给前端"""
        await self.send(text_data=json.dumps(event['payload']))
    
    async def resource_message(self, event):
        """接收Channel Layer的资源监控数据并推送给前端"""
        await self.send(text_data=json.dumps(event['payload']))