import io, time, psutil, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from server import app
client = app.test_client()
pdf_path = os.path.join(os.path.dirname(__file__), '..', 'output', 'master', 'CMDS.pdf')
with open(pdf_path, 'rb') as f:
    pdf_bytes = f.read()

peak = 0
def sample():
    global peak
    peak = max(peak, psutil.Process().memory_info().rss)

# Job 1: small pasted notes
t0 = time.perf_counter()
r1 = client.post('/api/structure-research', json={'notes': 'The objective is to measure recovery. We collected 60 samples in the first trial.', 'template_id': 'general'})
sample()
print('job1', r1.status_code, round((time.perf_counter()-t0)*1000,1), 'ms', 'rss_mb', round(psutil.Process().memory_info().rss/1024/1024,1))

# Job 2: multi-page PDF
t0 = time.perf_counter()
up = client.post('/api/upload-multi', data={'files': (io.BytesIO(pdf_bytes), 'CMDS.pdf')})
blocks = up.get_json()['blocks']
r2 = client.post('/api/structure-research', json={'blocks': blocks, 'template_id': 'ieee'})
sample()
print('job2', r2.status_code, round((time.perf_counter()-t0)*1000,1), 'ms', 'rss_mb', round(psutil.Process().memory_info().rss/1024/1024,1), 'blocks', len(blocks))

# Job 3: same PDF again
t0 = time.perf_counter()
up = client.post('/api/upload-multi', data={'files': (io.BytesIO(pdf_bytes), 'CMDS.pdf')})
blocks = up.get_json()['blocks']
r3 = client.post('/api/structure-research', json={'blocks': blocks, 'template_id': 'ieee'})
sample()
print('job3', r3.status_code, round((time.perf_counter()-t0)*1000,1), 'ms', 'rss_mb', round(psutil.Process().memory_info().rss/1024/1024,1), 'blocks', len(blocks))

print('peak_rss_mb', round(peak/1024/1024,1))