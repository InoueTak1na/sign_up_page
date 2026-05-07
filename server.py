#!/usr/bin/env python3
import csv
import json
import os
import tempfile
import threading
import urllib.parse
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler
from socketserver import ThreadingMixIn, TCPServer
from datetime import datetime, timezone, timedelta

DATA_FILE = 'data.csv'
FIELDNAMES = ['name', 'phone', 'company', 'events', 'status', 'updated_at']
FILE_LOCK = threading.Lock()


def ensure_data_file():
    with FILE_LOCK:
        if not os.path.exists(DATA_FILE):
            with open(DATA_FILE, 'w', encoding='utf-8', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
                writer.writeheader()


def load_records():
    with FILE_LOCK:
        if not os.path.exists(DATA_FILE):
            return []
        with open(DATA_FILE, 'r', encoding='utf-8', newline='') as f:
            reader = csv.DictReader(f)
            return [row for row in reader]


def save_records(records):
    with FILE_LOCK:
        dirname = os.path.dirname(DATA_FILE) or '.'
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', newline='', delete=False, dir=dirname) as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()
            writer.writerows(records)
            temp_name = f.name
        os.replace(temp_name, DATA_FILE)


def normalize_record(record):
    return {
        'name': record.get('name', '').strip(),
        'phone': record.get('phone', '').strip(),
        'company': record.get('company', '').strip(),
        'events': json.dumps(record.get('events', []), ensure_ascii=False),
        'status': record.get('status', 'submitted'),
        'updated_at': record.get('updated_at', datetime.now(timezone(timedelta(hours=8))).isoformat())
    }


def find_record_by_phone(records, phone):
    for record in records:
        if record.get('phone') == phone:
            return record
    return None


def json_response(handler, data, status=HTTPStatus.OK):
    payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
    handler.send_response(status)
    handler.send_header('Content-Type', 'application/json; charset=utf-8')
    handler.send_header('Content-Length', str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def parse_query(path):
    parsed = urllib.parse.urlparse(path)
    return parsed.path, urllib.parse.parse_qs(parsed.query)


class SignupRequestHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        path, query = parse_query(self.path)
        if path == '/api/status':
            phone = query.get('phone', [''])[0].strip()
            if not phone:
                return self.send_error(HTTPStatus.BAD_REQUEST, '缺少 phone 参数')
            records = load_records()
            record = find_record_by_phone(records, phone)
            if not record:
                return self.send_error(HTTPStatus.NOT_FOUND, '未找到报名记录')
            data = {
                'name': record['name'],
                'phone': record['phone'],
                'company': record['company'],
                'events': json.loads(record['events']),
                'status': record['status'],
                'updated_at': record['updated_at']
            }
            return json_response(self, {'exists': True, 'data': data})
        return super().do_GET()

    def do_POST(self):
        path, _ = parse_query(self.path)
        if path != '/api/signup':
            return self.send_error(HTTPStatus.NOT_FOUND, '接口不存在')

        content_length = int(self.headers.get('Content-Length', '0'))
        if content_length <= 0:
            return self.send_error(HTTPStatus.BAD_REQUEST, '请求体为空')

        body = self.rfile.read(content_length).decode('utf-8')
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            return self.send_error(HTTPStatus.BAD_REQUEST, '无效的 JSON 请求体')

        name = payload.get('name', '').strip()
        phone = payload.get('phone', '').strip()
        events = payload.get('events') or []
        company = payload.get('company', '').strip()
        original_phone = payload.get('originalPhone', '').strip()

        if not name or not phone or not isinstance(events, list) or len(events) == 0:
            return self.send_error(HTTPStatus.BAD_REQUEST, '缺少报名必要参数')
        if not phone.isdigit() or len(phone) != 11 or not phone.startswith('1') or phone[1] not in '3456789':
            return self.send_error(HTTPStatus.BAD_REQUEST, '手机号格式不正确')

        records = load_records()
        existing = find_record_by_phone(records, phone)

        if original_phone and original_phone != phone:
            old_record = find_record_by_phone(records, original_phone)
            if old_record:
                records = [row for row in records if row.get('phone') != original_phone]

        new_record = normalize_record({
            'name': name,
            'phone': phone,
            'company': company,
            'events': events,
            'status': 'submitted',
            'updated_at': datetime.now(timezone(timedelta(hours=8))).isoformat()
        })

        if existing:
            records = [row for row in records if row.get('phone') != phone]
        records.append(new_record)
        save_records(records)

        return json_response(self, {'success': True, 'data': {
            'name': new_record['name'],
            'phone': new_record['phone'],
            'company': new_record['company'],
            'events': json.loads(new_record['events']),
            'status': new_record['status'],
            'updated_at': new_record['updated_at']
        }})

    def do_DELETE(self):
        path, query = parse_query(self.path)
        if path != '/api/signup':
            return self.send_error(HTTPStatus.NOT_FOUND, '接口不存在')
        phone = query.get('phone', [''])[0].strip()
        if not phone:
            return self.send_error(HTTPStatus.BAD_REQUEST, '缺少 phone 参数')

        records = load_records()
        if not find_record_by_phone(records, phone):
            return self.send_error(HTTPStatus.NOT_FOUND, '未找到报名记录')

        records = [row for row in records if row.get('phone') != phone]
        save_records(records)
        return json_response(self, {'success': True})


class ThreadedTCPServer(ThreadingMixIn, TCPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == '__main__':
    ensure_data_file()
    port = 8000
    with ThreadedTCPServer(('', port), SignupRequestHandler) as httpd:
        print(f'本地报名服务已启动：http://localhost:{port}/')
        print('数据文件：', os.path.abspath(DATA_FILE))
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print('\n已停止服务')
