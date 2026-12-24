"""用真实的 Host 和路径检验分流。只向实验机发请求。"""
import http.client
import json

IP = '192.168.80.134'
HOST = 'plus.delivery.example.com'
STATUS = 'status.delivery.example.com'


def request(host, path, force=None, method="GET"):
    client = http.client.HTTPConnection(IP, timeout=4)
    heads = {'Host': host, 'Connection': 'close'}
    if force:
        heads['X-Canary'] = force
    try:
        client.request(method, path, headers=heads)
        r = client.getresponse()
        return r.status, r.getheader("X-Release"), r.getheader("X-Served-By"), r.read()
    finally:
        client.close()


def check():
    for hint, version in (('never', 'v1'), ('always', 'v2')):
        status, release, pod, raw = request(HOST, '/version', hint)
        obj = json.loads(raw)
        assert status == 200 and release == version == obj['release']
        assert obj['pod'] == pod and obj['service'] == 'parcel'
        print(HOST, '/version', hint, status, release, pod)
    alt, page = request(HOST, '/station'), request(STATUS, '/')
    assert alt[0] == page[0] == 200 and alt[3] == page[3] and '快递站' in page[3].decode()
    print(HOST, '/station', alt[0], 'station')
    print(STATUS, '/', page[0], 'station (same HTML)')
    for host, path, method in ((HOST, '/metrics', 'GET'), (STATUS, '/receive', 'POST')):
        status = request(host, path, method=method)[0]
        assert status == 404, (path, status)
        print(host, path, method, status, 'internal only')


if __name__ == '__main__':
    check()
