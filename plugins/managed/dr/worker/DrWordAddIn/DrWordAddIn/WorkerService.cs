using System;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;

namespace DrWordAddIn
{
    public sealed class WorkerService : IDisposable
    {
        private readonly ControllerClient _client;
        private readonly WordExecutionEngine _engine;
        private readonly LocalArtifactStore _store;
        private readonly string _runId;
        private readonly string _workerId;
        private readonly string _deviceName;
        private readonly string _packageVersion;
        private readonly Action<ArtifactResult> _completed;
        private readonly Action<Exception> _error;
        private Timer? _pollTimer;
        private Timer? _heartbeatTimer;
        private WorkerLease? _lease;
        private int _polling;

        public WorkerService(ControllerClient client, string runId, string workerId, string deviceName, string packageVersion, Action<ArtifactResult> completed, Action<Exception> error, LocalArtifactStore? store = null, WordExecutionEngine? engine = null)
        {
            _client = client;
            _runId = runId;
            _workerId = workerId;
            _deviceName = deviceName;
            _packageVersion = packageVersion;
            _completed = completed;
            _error = error;
            _store = store ?? new LocalArtifactStore();
            _engine = engine ?? new WordExecutionEngine();
        }

        public string? LatestArtifactPath { get; private set; }

        public async Task StartAsync()
        {
            _lease = await _client.RegisterWorker(_runId, _workerId, _deviceName, _packageVersion);
            _pollTimer = new Timer(async _ => await PollSafely(), null, TimeSpan.Zero, TimeSpan.FromSeconds(5));
            _heartbeatTimer = new Timer(async _ => await HeartbeatSafely(), null, TimeSpan.FromSeconds(10), TimeSpan.FromSeconds(15));
        }

        private async Task PollSafely()
        {
            if (_lease == null || Interlocked.Exchange(ref _polling, 1) == 1) return;
            try
            {
                var submission = await _client.Poll(_workerId, _lease.FencingToken);
                if (submission == null) return;
                var result = new ArtifactResult();
                Exception? failure = null;
                try
                {
                    var sourcePath = submission.Payload["source_path"]?.Value<string>();
                    if (string.IsNullOrWhiteSpace(sourcePath)) throw new InvalidOperationException("Submission payload is missing source_path");
                    result = _engine.ApplyBatch(sourcePath, submission.ToEditBatch(), _store);
                    LatestArtifactPath = result.Path;
                }
                catch (Exception exception)
                {
                    failure = exception;
                }
                var workerResult = new WorkerResult
                {
                    WorkerId = _workerId,
                    FencingToken = _lease.FencingToken,
                    IdempotencyKey = submission.IdempotencyKey,
                    Success = failure == null && result.Failures.Count == 0,
                    Result = new JObject
                    {
                        ["path"] = result.Path,
                        ["sha256"] = result.Sha256,
                        ["revision_count"] = result.RevisionCount,
                        ["existing_revision_count"] = result.ExistingRevisionCount,
                        ["comment_count"] = result.CommentCount,
                        ["failures"] = JArray.FromObject(result.Failures),
                        ["worker_error"] = failure?.Message ?? "",
                    },
                };
                await _client.Complete(workerResult);
                _completed(result);
            }
            catch (Exception exception)
            {
                _error(exception);
            }
            finally
            {
                Interlocked.Exchange(ref _polling, 0);
            }
        }

        private async Task HeartbeatSafely()
        {
            if (_lease == null) return;
            try { await _client.Heartbeat(_workerId, _lease.FencingToken); }
            catch (Exception exception) { _error(exception); }
        }

        public void Dispose()
        {
            _pollTimer?.Dispose();
            _heartbeatTimer?.Dispose();
        }
    }
}
