from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit
from http.cookies import CookieError, SimpleCookie
import json
import mimetypes
import secrets
import time
import hashlib
import os
import subprocess
import threading

ROOT = Path(os.environ["NAS_ROOT"]).resolve(strict=True)
HERE = Path(__file__).parent
USERNAME = os.environ["NAS_USERNAME"]
PASSWORD = os.environ["NAS_PASSWORD"]
if not ROOT.is_dir() or not USERNAME or not PASSWORD:
    raise RuntimeError("Configure NAS_ROOT, NAS_USERNAME and NAS_PASSWORD before starting.")
PAGE = (HERE / 'nas.html').read_bytes()
LOGIN_PAGE = (HERE / 'nas_login.html').read_bytes()
SESSIONS = {}
FAILED_LOGINS = []
CACHE = ROOT / '.nas-cache'
CACHE.mkdir(exist_ok=True)
FFMPEG = next((HERE / 'ffmpeg').rglob('ffmpeg.exe'), None)
FFPROBE = next((HERE / 'ffmpeg').rglob('ffprobe.exe'), None)
VIDEO_JOBS = {}
VIDEO_LOCK = threading.Lock()
SUBTITLE_LABELS = {}
VIDEO_METADATA = {}
NETWORK_TEST_PAYLOAD = bytes(1024 * 1024)
VIDEO_QUALITIES = {
    '360': (360, '300k', '380k', '760k', '48k'),
    '720': (720, '1200k', '1500k', '3000k', '96k'),
    '1080': (1080, '2800k', '3500k', '7000k', '128k'),
    '1440': (1440, '5000k', '6250k', '12500k', '160k'),
    '2160': (2160, '10000k', '12500k', '25000k', '192k'),
}
MAX_UPLOAD = 1024 * 1024 * 1024
IMAGE_EXT = {'.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.avif'}
VIDEO_EXT = {'.mp4', '.m4v', '.webm', '.ogv', '.mov', '.mkv', '.avi', '.wmv', '.flv'}
CONVERT_EXT = {'.mkv', '.avi', '.wmv', '.flv'}
DOC_EXT = {'.pdf', '.txt', '.md', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.csv', '.rtf'}
MIME_OVERRIDES = {'.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm', '.ogv': 'video/ogg'}


def safe_path(raw):
    path = (ROOT / unquote(raw).lstrip('/')).resolve()
    if not path.is_relative_to(ROOT) or path == CACHE or CACHE in path.parents:
        raise ValueError('Invalid path')
    return path


def cache_file(path):
    stat = path.stat()
    key = hashlib.sha256(f'{path}|{stat.st_size}|{stat.st_mtime_ns}'.encode()).hexdigest()[:24]
    return CACHE / (key + '.mp4')


def subtitle_file(path):
    return cache_file(path).with_suffix('.vtt')


def ensure_subtitle(path):
    output = subtitle_file(path)
    if output.is_file() or not FFMPEG or not FFPROBE:
        return
    try:
        probe = subprocess.run(
            [str(FFPROBE), '-v', 'error', '-select_streams', 's',
             '-show_entries', 'stream=index,codec_name', '-of', 'json', str(path)],
            capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        streams = json.loads(probe.stdout).get('streams', []) if probe.returncode == 0 else []
        subtitle = next((item for item in streams if item.get('codec_name') in ('subrip', 'ass', 'ssa', 'webvtt')), None)
        if subtitle:
            subprocess.run([str(FFMPEG), '-y', '-nostdin', '-v', 'error', '-i', str(path),
                            '-map', f"0:{subtitle['index']}", '-f', 'webvtt', str(output)],
                           capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        output.unlink(missing_ok=True)


def subtitle_label(path):
    key = str(cache_file(path))
    if key in SUBTITLE_LABELS:
        return SUBTITLE_LABELS[key]
    label = None
    if subtitle_file(path).is_file() and FFPROBE:
        try:
            probe = subprocess.run(
                [str(FFPROBE), '-v', 'error', '-select_streams', 's:0',
                 '-show_entries', 'stream_tags=title,language,handler_name', '-of', 'json', str(path)],
                capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            tags = (json.loads(probe.stdout).get('streams') or [{}])[0].get('tags', {}) if probe.returncode == 0 else {}
            label = tags.get('title') or tags.get('handler_name') or tags.get('language')
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
            pass
    SUBTITLE_LABELS[key] = label
    return label


def quality_file(path, quality):
    return CACHE / (cache_file(path).stem + f'-{quality}p.mp4')


def cleanup_video_cache(path, keep_quality=None):
    stem = cache_file(path).stem
    keep = quality_file(path, keep_quality) if keep_quality in VIDEO_QUALITIES else None
    for item in CACHE.glob(stem + '*.mp4'):
        if item == keep or item.name.endswith('.partial.mp4'):
            continue
        try:
            item.unlink()
        except OSError:
            pass


def video_metadata(path):
    key = str(cache_file(path))
    if key in VIDEO_METADATA:
        return VIDEO_METADATA[key]
    metadata = {'width': 0, 'height': 0, 'qualities': ['360'], 'videoCodec': '', 'audioCodec': '',
                'audioChannels': 0, 'audioLayout': '', 'hdr': False, 'dolbyVision': False, 'features': []}
    if FFPROBE:
        try:
            probe = subprocess.run(
                [str(FFPROBE), '-v', 'error',
                 '-show_entries', 'stream=codec_type,codec_name,profile,width,height,pix_fmt,color_space,color_transfer,color_primaries,channels,channel_layout:stream_side_data',
                 '-of', 'json', str(path)],
                capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            streams = json.loads(probe.stdout).get('streams') or [] if probe.returncode == 0 else []
            stream = next((item for item in streams if item.get('codec_type') == 'video'), {})
            audio = next((item for item in streams if item.get('codec_type') == 'audio'), {})
            metadata['width'] = int(stream.get('width') or 0)
            metadata['height'] = int(stream.get('height') or 0)
            metadata['videoCodec'] = stream.get('codec_name') or ''
            metadata['audioCodec'] = audio.get('codec_name') or ''
            metadata['audioChannels'] = int(audio.get('channels') or 0)
            metadata['audioLayout'] = audio.get('channel_layout') or ''
            transfer = (stream.get('color_transfer') or '').lower()
            primaries = (stream.get('color_primaries') or '').lower()
            side_data = stream.get('side_data_list') or []
            side_text = json.dumps(side_data, ensure_ascii=False).lower()
            profile = (stream.get('profile') or '').lower()
            metadata['dolbyVision'] = 'dovi' in side_text or 'dolby vision' in side_text or 'dolby vision' in profile
            metadata['hdr'] = metadata['dolbyVision'] or transfer in ('smpte2084', 'arib-std-b67') or 'bt2020' in primaries
            available = [name for name, values in VIDEO_QUALITIES.items() if values[0] <= metadata['height']]
            metadata['qualities'] = available or ['360']
            features = []
            if metadata['dolbyVision']:
                features.append('杜比视界')
            elif metadata['hdr']:
                features.append('HDR')
            codec_label = {'h264': 'H.264', 'hevc': 'H.265/HEVC', 'av1': 'AV1', 'vp9': 'VP9'}.get(metadata['videoCodec'], metadata['videoCodec'].upper())
            if codec_label:
                features.append(codec_label)
            channels = metadata['audioChannels']
            if channels:
                features.append('立体声 2.0' if channels == 2 else ('单声道' if channels == 1 else f'{channels} 声道'))
            metadata['features'] = features
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
            pass
    VIDEO_METADATA[key] = metadata
    return metadata


def convert_quality(source, output, quality, job):
    partial = output.with_suffix('.partial.mp4')
    try:
        if not FFMPEG:
            raise RuntimeError('视频转换组件尚未安装')
        height, bitrate, maxrate, bufsize, audio_bitrate = VIDEO_QUALITIES[quality]
        metadata = video_metadata(source)
        partial.unlink(missing_ok=True)
        remux_video = height >= metadata['height'] and metadata['videoCodec'] in ('h264', 'hevc')
        copy_audio = metadata['audioCodec'] in ('', 'aac', 'ac3', 'eac3')
        command = [str(FFMPEG), '-y', '-nostdin', '-v', 'error', '-i', str(source),
                   '-map', '0:v:0', '-map', '0:a:0?', '-sn']
        if remux_video:
            command += ['-c:v', 'copy']
            if metadata['videoCodec'] == 'hevc':
                command += ['-tag:v', 'hvc1']
            job['method'] = f'正在快速封装 {height}P' if copy_audio else f'正在处理 {height}P 音轨'
        else:
            scale = f"scale=w=-2:h='trunc(min(ih,{height})/2)*2'"
            if metadata['hdr']:
                scale = "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p," + scale
            command += ['-vf', scale, '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
                        '-b:v', bitrate, '-maxrate', maxrate, '-bufsize', bufsize]
            job['method'] = f'正在生成 {height}P' + ('（HDR 转 SDR）' if metadata['hdr'] else '')
        if copy_audio:
            command += ['-c:a', 'copy']
        else:
            command += ['-c:a', 'aac', '-b:a', '256k' if metadata['audioChannels'] > 2 else audio_bitrate]
            if metadata['audioChannels'] > 6:
                command += ['-ac', '6']
        command += ['-movflags', '+faststart', '-progress', 'pipe:1', str(partial)]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, creationflags=subprocess.CREATE_NO_WINDOW) as process:
            lines = []
            for line in process.stdout:
                line = line.strip()
                if line.startswith(('out_time_us=', 'out_time_ms=')) and job.get('duration'):
                    try:
                        seconds = int(line.split('=', 1)[1]) / 1_000_000
                        job['progress'] = min(99, max(0, round(seconds / job['duration'] * 100)))
                    except ValueError:
                        pass
                elif line and (line.startswith('[') or line.startswith('Error')):
                    lines.append(line)
                    lines = lines[-10:]
            if process.wait():
                raise RuntimeError('画质转换失败：' + ('; '.join(lines[-2:]) or '格式不受支持'))
        os.replace(partial, output)
        cleanup_video_cache(source, quality)
        ensure_subtitle(source)
        job.update(status='ready', progress=100, hasSubtitle=subtitle_file(source).is_file(), subtitleLabel=subtitle_label(source))
    except Exception as error:
        partial.unlink(missing_ok=True)
        job.update(status='error', error=str(error))


def convert_video(source, output, job):
    partial = output.with_suffix('.partial.mp4')
    try:
        if not FFMPEG or not FFPROBE:
            raise RuntimeError('视频转换组件尚未安装')
        probe = subprocess.run(
            [str(FFPROBE), '-v', 'error', '-show_entries', 'stream=index,codec_name,codec_type:format=duration', '-of', 'json', str(source)],
            capture_output=True, text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if probe.returncode:
            raise RuntimeError('无法读取视频格式')
        info = json.loads(probe.stdout)
        streams = info.get('streams', [])
        video = next((x for x in streams if x.get('codec_type') == 'video'), None)
        audio = next((x for x in streams if x.get('codec_type') == 'audio'), None)
        subtitle = next((x for x in streams if x.get('codec_type') == 'subtitle' and x.get('codec_name') in ('subrip', 'ass', 'ssa', 'webvtt')), None)
        if not video:
            raise RuntimeError('文件中没有视频轨道')
        duration = float(info.get('format', {}).get('duration') or 0)
        job['duration'] = duration
        copy_video = video.get('codec_name') == 'h264'
        copy_audio = not audio or audio.get('codec_name') == 'aac'
        job['method'] = '快速封装' if copy_video and copy_audio else '格式转换'
        command = [str(FFMPEG), '-y', '-nostdin', '-v', 'error', '-i', str(source), '-map', '0:v:0', '-map', '0:a:0?', '-sn']
        command += ['-c:v', 'copy'] if copy_video else ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '24', '-pix_fmt', 'yuv420p']
        command += ['-c:a', 'copy'] if copy_audio else ['-c:a', 'aac', '-b:a', '160k']
        command += ['-movflags', '+faststart', '-progress', 'pipe:1', str(partial)]
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              creationflags=subprocess.CREATE_NO_WINDOW) as process:
            lines = []
            for line in process.stdout:
                line = line.strip()
                if line.startswith(('out_time_us=', 'out_time_ms=')) and duration:
                    try:
                        seconds = int(line.split('=', 1)[1]) / 1_000_000
                        job['progress'] = min(99, max(0, round(seconds / duration * 100)))
                    except ValueError:
                        pass
                elif line:
                    lines.append(line)
                    lines = lines[-10:]
            if process.wait():
                raise RuntimeError('视频处理失败：' + ('; '.join(lines[-2:]) or '格式不受支持'))
        os.replace(partial, output)
        if subtitle:
            subprocess.run([str(FFMPEG), '-y', '-nostdin', '-v', 'error', '-i', str(source), '-map', f"0:{subtitle['index']}", '-f', 'webvtt', str(subtitle_file(source))],
                           capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
        job.update(status='ready', progress=100, hasSubtitle=subtitle_file(source).is_file(), subtitleLabel=subtitle_label(source))
    except Exception as error:
        partial.unlink(missing_ok=True)
        job.update(status='error', error=str(error))


def video_state(source, quality='original'):
    if quality in VIDEO_QUALITIES:
        output = quality_file(source, quality)
        cleanup_video_cache(source, quality)
        if output.is_file():
            ensure_subtitle(source)
            return {'status': 'ready', 'progress': 100, 'hasSubtitle': subtitle_file(source).is_file(), 'subtitleLabel': subtitle_label(source)}
        key = str(output)
        with VIDEO_LOCK:
            job = VIDEO_JOBS.get(key)
            if not job:
                job = {'status': 'processing', 'progress': 0, 'method': '正在分析'}
                VIDEO_JOBS[key] = job
                if FFPROBE:
                    probe = subprocess.run([str(FFPROBE), '-v', 'error', '-show_entries', 'format=duration',
                                            '-of', 'default=noprint_wrappers=1:nokey=1', str(source)],
                                           capture_output=True, text=True, timeout=60,
                                           creationflags=subprocess.CREATE_NO_WINDOW)
                    if probe.returncode == 0:
                        try:
                            job['duration'] = float(probe.stdout.strip())
                        except ValueError:
                            pass
                threading.Thread(target=convert_quality, args=(source, output, quality, job), daemon=True).start()
            return dict(job)
    output = cache_file(source)
    if output.is_file():
        return {'status': 'ready', 'progress': 100, 'hasSubtitle': subtitle_file(source).is_file(), 'subtitleLabel': subtitle_label(source)}
    key = str(output)
    with VIDEO_LOCK:
        job = VIDEO_JOBS.get(key)
        if not job:
            job = {'status': 'processing', 'progress': 0, 'method': '正在分析'}
            VIDEO_JOBS[key] = job
            threading.Thread(target=convert_video, args=(source, output, job), daemon=True).start()
        return dict(job)


def kind(path):
    if path.is_dir():
        return 'folder'
    ext = path.suffix.lower()
    if ext in IMAGE_EXT:
        return 'image'
    if ext in VIDEO_EXT:
        return 'video'
    if ext in DOC_EXT:
        return 'document'
    return 'other'


class Handler(BaseHTTPRequestHandler):
    def auth(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get('Cookie', ''))
            token = cookie['nas_session'].value
        except (KeyError, ValueError, CookieError):
            return False
        expires = SESSIONS.get(token, 0)
        if expires <= time.time():
            SESSIONS.pop(token, None)
            return False
        return True

    def session_token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get('Cookie', ''))
            return cookie['nas_session'].value
        except (KeyError, ValueError, CookieError):
            return ''

    def same_origin(self, custom_header):
        host = self.headers.get('Host', '')
        trusted_hosts = {value.strip().lower() for value in os.environ.get('NAS_TRUSTED_HOSTS', '').split(',') if value.strip()}
        allowed = host == '127.0.0.1:8765' or host in trusted_hosts
        origin = ('http://' if host == '127.0.0.1:8765' else 'https://') + host
        return allowed and self.headers.get('Origin') == origin and self.headers.get(custom_header) == '1'

    def common(self, page=False):
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        if page:
            self.send_header('Content-Security-Policy', "default-src 'none'; img-src 'self' data: blob:; media-src 'self'; connect-src 'self'; font-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'")

    def respond(self, code, body, content_type='text/plain; charset=utf-8', head=False, page=False):
        data = body.encode('utf-8') if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.common(page)
        self.end_headers()
        if not head:
            self.wfile.write(data)

    def serve_file(self, target, inline=False, head=False):
        if not target.is_file() or (inline and kind(target) not in ('image', 'video')):
            return self.respond(404, 'Not found', head=head)
        size = target.stat().st_size
        start, end, status = 0, max(0, size - 1), 200
        byte_range = self.headers.get('Range', '')
        if byte_range:
            try:
                if not byte_range.startswith('bytes=') or ',' in byte_range:
                    raise ValueError()
                first, last = byte_range[6:].split('-', 1)
                if not first and not last:
                    raise ValueError()
                if first:
                    start = int(first)
                    end = min(int(last), size - 1) if last else size - 1
                else:
                    start = max(0, size - int(last))
                    end = size - 1
                if size == 0 or start < 0 or end < start or start >= size:
                    raise ValueError()
                status = 206
            except ValueError:
                self.send_response(416)
                self.send_header('Content-Range', f'bytes */{size}')
                self.send_header('Content-Length', '0')
                self.common()
                self.end_headers()
                return
        length = end - start + 1 if size else 0
        content_type = MIME_OVERRIDES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        if not inline:
            content_type = 'application/octet-stream'
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Disposition', ('inline' if inline else 'attachment') + "; filename*=UTF-8''" + quote(target.name))
        self.send_header('Accept-Ranges', 'bytes')
        if status == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length', str(length))
        self.common()
        self.end_headers()
        if head:
            return
        try:
            with target.open('rb') as source:
                source.seek(start)
                remaining = length
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_HEAD(self):
        self.handle_get(head=True)

    def do_GET(self):
        self.handle_get()

    def handle_get(self, head=False):
        route = urlsplit(self.path)
        if route.path == '/':
            return self.respond(200, PAGE if self.auth() else LOGIN_PAGE, 'text/html; charset=utf-8', head=head, page=True)
        if not self.auth():
            return self.respond(401, '请先登录', head=head)
        if route.path == '/api/network-test':
            return self.respond(200, NETWORK_TEST_PAYLOAD, 'application/octet-stream', head=head)
        asset_names = {'plyr.js', 'plyr.css', 'plyr.svg', 'viewer.min.js', 'viewer.min.css',
                       'tui-color-picker.min.js', 'tui-color-picker.min.css',
                       'tui-image-editor.min.js', 'tui-image-editor.min.css'}
        if route.path.startswith('/assets/') and route.path.rsplit('/', 1)[1] in asset_names:
            asset = HERE / 'assets' / route.path.rsplit('/', 1)[1]
            content_type = {'.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml'}[asset.suffix]
            return self.respond(200, asset.read_bytes(), content_type, head=head)
        if route.path not in ('/api/list', '/api/video', '/file', '/preview', '/stream', '/subtitle'):
            return self.respond(404, 'Not found', head=head)
        raw = parse_qs(route.query).get('path', [''])[0]
        try:
            target = safe_path(raw)
        except ValueError:
            return self.respond(400, 'Invalid path', head=head)
        query = parse_qs(route.query)
        quality = query.get('quality', ['original'])[0]
        if quality not in VIDEO_QUALITIES and quality not in ('original', 'auto'):
            return self.respond(400, 'Invalid quality', head=head)
        if route.path == '/api/video':
            if not target.is_file() or target.suffix.lower() not in VIDEO_EXT:
                return self.respond(404, 'Not found', head=head)
            metadata = video_metadata(target)
            if quality == 'auto':
                if query.get('network', ['remote'])[0] == 'lan':
                    selected = max(metadata['qualities'], key=lambda item: VIDEO_QUALITIES[item][0])
                else:
                    remote = [item for item in metadata['qualities'] if VIDEO_QUALITIES[item][0] <= 720]
                    selected = max(remote or metadata['qualities'], key=lambda item: VIDEO_QUALITIES[item][0])
            else:
                selected = quality if quality in metadata['qualities'] else max(metadata['qualities'], key=lambda item: VIDEO_QUALITIES[item][0])
            state = video_state(target, selected)
            state.update(metadata, selectedQuality=selected, qualityMode=quality)
            return self.respond(200, json.dumps(state, ensure_ascii=False), 'application/json; charset=utf-8', head=head)
        if route.path == '/stream':
            if not target.is_file() or target.suffix.lower() not in VIDEO_EXT:
                return self.respond(404, 'Not found', head=head)
            if quality in VIDEO_QUALITIES and quality not in video_metadata(target)['qualities']:
                return self.respond(404, 'Quality unavailable', head=head)
            if quality == 'original' and target.suffix.lower() not in CONVERT_EXT:
                return self.respond(404, 'Not found', head=head)
            return self.serve_file(quality_file(target, quality) if quality in VIDEO_QUALITIES else cache_file(target), inline=True, head=head)
        if route.path == '/subtitle':
            if not target.is_file() or target.suffix.lower() not in VIDEO_EXT or not subtitle_file(target).is_file():
                return self.respond(404, 'Not found', head=head)
            return self.respond(200, subtitle_file(target).read_bytes(), 'text/vtt; charset=utf-8', head=head)
        if route.path in ('/file', '/preview'):
            return self.serve_file(target, inline=route.path == '/preview', head=head)
        if not target.is_dir():
            return self.respond(404, 'Not found', head=head)
        entries = []
        for item in target.iterdir():
            if item == CACHE:
                continue
            try:
                resolved = safe_path(str(item.relative_to(ROOT)))
                stats = resolved.stat()
            except (ValueError, OSError):
                continue
            entries.append({
                'name': item.name,
                'path': item.relative_to(ROOT).as_posix(),
                'kind': kind(resolved),
                'size': stats.st_size if resolved.is_file() else None,
                'modified': stats.st_mtime,
            })
        entries.sort(key=lambda x: (x['kind'] != 'folder', x['name'].lower()))
        data = json.dumps({'path': target.relative_to(ROOT).as_posix() if target != ROOT else '', 'items': entries}, ensure_ascii=False)
        self.respond(200, data, 'application/json; charset=utf-8', head=head)

    def do_POST(self):
        route = urlsplit(self.path)
        if route.path == '/api/login':
            if not self.same_origin('X-NAS-Login'):
                return self.respond(403, 'Forbidden')
            now = time.time()
            FAILED_LOGINS[:] = [t for t in FAILED_LOGINS if now - t < 300]
            if len(FAILED_LOGINS) >= 8:
                return self.respond(429, '尝试次数过多，请稍后重试')
            try:
                length = int(self.headers.get('Content-Length', '-1'))
                if length < 1 or length > 1024:
                    raise ValueError()
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise ValueError()
                username = data.get('username', '')
                password = data.get('password', '')
                if not isinstance(username, str) or not isinstance(password, str):
                    raise ValueError()
            except (ValueError, json.JSONDecodeError):
                return self.respond(400, '请求无效')
            username_matches = secrets.compare_digest(username.encode('utf-8', 'surrogatepass'), USERNAME.encode('utf-8'))
            password_matches = secrets.compare_digest(password.encode('utf-8', 'surrogatepass'), PASSWORD.encode('utf-8'))
            if not (username_matches and password_matches):
                FAILED_LOGINS.append(now)
                return self.respond(401, '账号或密码不正确')
            FAILED_LOGINS.clear()
            token = secrets.token_urlsafe(32)
            SESSIONS[token] = now + 12 * 3600
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', '11')
            self.send_header('Set-Cookie', f'nas_session={token}; Path=/; Max-Age=43200; HttpOnly; Secure; SameSite=Lax')
            self.common()
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
            return
        if route.path == '/api/logout':
            if not self.same_origin('X-NAS-Logout'):
                return self.respond(403, 'Forbidden')
            SESSIONS.pop(self.session_token(), None)
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.send_header('Set-Cookie', 'nas_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax')
            self.common()
            self.end_headers()
            return
        if not self.auth():
            return self.respond(401, '请先登录')
        if route.path == '/api/image/save':
            if not self.same_origin('X-NAS-ImageSave'):
                return self.respond(403, 'Forbidden')
            created = False
            destination = None
            try:
                size = int(self.headers.get('Content-Length', '-1'))
                source = safe_path(parse_qs(route.query).get('path', [''])[0])
                name = unquote(self.headers.get('X-File-Name', ''))
                if (size < 1 or size > 100 * 1024 * 1024 or not source.is_file() or kind(source) != 'image'
                        or not name.lower().endswith('.png') or name in ('.', '..') or '/' in name or '\\' in name):
                    raise ValueError('图片或文件名无效')
                destination = safe_path(str((source.parent / name).relative_to(ROOT)))
                if destination.exists():
                    return self.respond(409, '同名文件已存在')
                with destination.open('xb') as output:
                    created = True
                    remaining = size
                    while remaining:
                        chunk = self.rfile.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise ConnectionError('图片数据不完整')
                        output.write(chunk)
                        remaining -= len(chunk)
                payload = json.dumps({'name': destination.name, 'path': destination.relative_to(ROOT).as_posix()}, ensure_ascii=False)
                return self.respond(201, payload, 'application/json; charset=utf-8')
            except (ValueError, OSError, ConnectionError) as error:
                if created and destination and destination.exists():
                    destination.unlink(missing_ok=True)
                return self.respond(400, str(error))
        if route.path in ('/api/mkdir', '/api/rename'):
            if not self.same_origin('X-NAS-Action'):
                return self.respond(403, 'Forbidden')
            try:
                length = int(self.headers.get('Content-Length', '-1'))
                if length < 1 or length > 2048:
                    raise ValueError('请求无效')
                data = json.loads(self.rfile.read(length))
                name = data.get('name', '')
                if not isinstance(name, str) or not name or name in ('.', '..') or any(c in name for c in '<>:"/\\|?*') or name[-1] in ' .':
                    raise ValueError('文件夹或文件名无效')
                if route.path == '/api/mkdir':
                    parent = safe_path(data.get('path', ''))
                    if not parent.is_dir():
                        raise ValueError('文件夹不存在')
                    destination = safe_path(str((parent / name).relative_to(ROOT)))
                    destination.mkdir(exist_ok=False)
                else:
                    source = safe_path(data.get('path', ''))
                    if not source.exists() or source == ROOT:
                        raise ValueError('文件不存在')
                    destination = safe_path(str((source.parent / name).relative_to(ROOT)))
                    if destination.exists():
                        raise ValueError('目标名称已存在')
                    old_cache = cache_file(source) if source.is_file() and source.suffix.lower() in CONVERT_EXT else None
                    old_subtitle = subtitle_file(source) if old_cache else None
                    source.rename(destination)
                    try:
                        if old_cache and old_cache.is_file():
                            os.replace(old_cache, cache_file(destination))
                        if old_subtitle and old_subtitle.is_file():
                            os.replace(old_subtitle, subtitle_file(destination))
                    except OSError:
                        pass
                return self.respond(200, '{"ok":true}', 'application/json; charset=utf-8')
            except (ValueError, OSError, AttributeError, json.JSONDecodeError) as error:
                return self.respond(400, str(error))
        if route.path != '/upload':
            return self.respond(404, 'Not found')
        if not self.same_origin('X-NAS-Upload'):
            return self.respond(403, 'Forbidden')
        created = False
        try:
            size = int(self.headers.get('Content-Length', '-1'))
            name = unquote(self.headers.get('X-File-Name', ''))
            folder = safe_path(parse_qs(route.query).get('path', [''])[0])
            if size < 0 or size > MAX_UPLOAD or not folder.is_dir() or name in ('', '.', '..') or '/' in name or '\\' in name:
                raise ValueError('Invalid upload')
            destination = safe_path(str((folder / name).relative_to(ROOT)))
            if destination.exists():
                return self.respond(409, 'File already exists')
            with destination.open('xb') as output:
                created = True
                remaining = size
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ConnectionError('Incomplete upload')
                    output.write(chunk)
                    remaining -= len(chunk)
            self.respond(201, 'Uploaded')
        except (ValueError, OSError, ConnectionError) as error:
            if created and destination.exists():
                destination.unlink(missing_ok=True)
            self.respond(400, str(error))


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 8765), Handler).serve_forever()
