using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography.X509Certificates;
using System.Text;
using System.Threading.Tasks;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace DrWordAddIn
{
    public sealed class ControllerException : Exception
    {
        public ControllerException(HttpStatusCode statusCode, string body) : base($"Controller returned {(int)statusCode}: {body}")
        {
            StatusCode = statusCode;
            Body = body;
        }
        public HttpStatusCode StatusCode { get; }
        public string Body { get; }
    }

    public sealed class ControllerClient : IDisposable
    {
        private readonly HttpClient _client;

        public ControllerClient(string baseUrl, string? apiToken = null, HttpMessageHandler? handler = null, X509Certificate2? certificate = null)
        {
            if (handler == null)
            {
                var clientHandler = new HttpClientHandler();
                if (certificate != null)
                {
                    clientHandler.ClientCertificateOptions = ClientCertificateOption.Manual;
                    clientHandler.ClientCertificates.Add(certificate);
                }
                handler = clientHandler;
            }
            _client = new HttpClient(handler) { BaseAddress = new Uri(baseUrl.TrimEnd('/') + "/") };
            _client.DefaultRequestHeaders.Accept.Add(new System.Net.Http.Headers.MediaTypeWithQualityHeaderValue("application/json"));
            if (!string.IsNullOrWhiteSpace(apiToken)) _client.DefaultRequestHeaders.Add("X-DR-Token", apiToken);
        }

        public async Task<WorkerLease> RegisterWorker(string runId, string workerId, string deviceName, string packageVersion, int leaseSeconds = 60)
        {
            return await Post<WorkerLease>($"runs/{runId}/workers/register", new JObject
            {
                ["worker_id"] = workerId,
                ["device_name"] = deviceName,
                ["package_version"] = packageVersion,
                ["lease_seconds"] = leaseSeconds,
            });
        }

        public async Task<Submission?> Poll(string workerId, int fencingToken)
        {
            return await Post<Submission?>($"workers/{workerId}/poll?fencing_token={fencingToken}", null);
        }

        public async Task Heartbeat(string workerId, int fencingToken)
        {
            await Post<JObject>($"workers/{workerId}/heartbeat?fencing_token={fencingToken}", null);
        }

        public async Task Complete(WorkerResult result)
        {
            await Post<JObject>($"workers/{result.WorkerId}/complete", JObject.FromObject(result));
        }

        public async Task<RunView> GetRun(string runId)
        {
            return await Get<RunView>($"runs/{runId}");
        }

        public async Task<List<IssueView>> GetIssues(string runId)
        {
            return await Get<List<IssueView>>($"runs/{runId}/issues");
        }

        public async Task ResolveIssue(string issueId, string actor, string decision, string evidence)
        {
            await Post<JObject>($"issues/{issueId}/resolve", new JObject
            {
                ["actor"] = actor,
                ["decision"] = decision,
                ["evidence"] = evidence,
            });
        }

        public async Task ApproveCompletion(string runId, string actor, string evidence)
        {
            await Post<JObject>($"runs/{runId}/complete", new JObject
            {
                ["actor"] = actor,
                ["kind"] = "COMPLETION",
                ["decision"] = "APPROVED",
                ["evidence"] = evidence,
            });
        }

        public async Task<JObject> Reconcile(string runId)
        {
            return await Post<JObject>($"runs/{runId}/reconcile", null);
        }

        public async Task<JObject> RequestRebase(string runId, string sourceKey, string actor)
        {
            return await Post<JObject>($"runs/{runId}/rebase", new JObject
            {
                ["source_key"] = sourceKey,
                ["actor"] = actor,
            });
        }

        public async Task<JObject> ApproveRebase(string runId, string actor, string evidence)
        {
            return await Post<JObject>($"runs/{runId}/rebase/approval", new JObject
            {
                ["actor"] = actor,
                ["kind"] = "REBASE",
                ["decision"] = "APPROVED",
                ["evidence"] = evidence,
            });
        }

        private async Task<T> Get<T>(string path)
        {
            var response = await _client.GetAsync(path);
            return await Read<T>(response);
        }

        private async Task<T> Post<T>(string path, JToken? payload)
        {
            var content = payload == null ? new StringContent("null", Encoding.UTF8, "application/json") : new StringContent(payload.ToString(Formatting.None), Encoding.UTF8, "application/json");
            var response = await _client.PostAsync(path, content);
            return await Read<T>(response);
        }

        private static async Task<T> Read<T>(HttpResponseMessage response)
        {
            var body = await response.Content.ReadAsStringAsync();
            if (!response.IsSuccessStatusCode) throw new ControllerException(response.StatusCode, body);
            if (string.IsNullOrWhiteSpace(body) || body == "null") return default(T)!;
            return JsonConvert.DeserializeObject<T>(body)!;
        }

        public void Dispose()
        {
            _client.Dispose();
        }
    }
}
