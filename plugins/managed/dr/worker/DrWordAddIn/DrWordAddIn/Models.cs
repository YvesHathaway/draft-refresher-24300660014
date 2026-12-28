using System;
using System.Collections.Generic;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace DrWordAddIn
{
    public sealed class EditOperation
    {
        [JsonProperty("target")] public string Target { get; set; } = "";
        [JsonProperty("evidence")] public string Evidence { get; set; } = "";
        [JsonProperty("operation")] public string Operation { get; set; } = "";
        [JsonProperty("old_value")] public JToken? OldValue { get; set; }
        [JsonProperty("new_value")] public JToken? NewValue { get; set; }
        [JsonProperty("review_required")] public bool ReviewRequired { get; set; }
        [JsonProperty("idempotency_key")] public string IdempotencyKey { get; set; } = Guid.NewGuid().ToString();
    }

    public sealed class EditBatch
    {
        [JsonProperty("run_id")] public string RunId { get; set; } = "";
        [JsonProperty("candidate_id")] public string CandidateId { get; set; } = "";
        [JsonProperty("role")] public string Role { get; set; } = "";
        [JsonProperty("operations")] public List<EditOperation> Operations { get; set; } = new List<EditOperation>();
    }

    public sealed class Submission
    {
        [JsonProperty("submission_id")] public string SubmissionId { get; set; } = "";
        [JsonProperty("run_id")] public string RunId { get; set; } = "";
        [JsonProperty("candidate_id")] public string CandidateId { get; set; } = "";
        [JsonProperty("idempotency_key")] public string IdempotencyKey { get; set; } = "";
        [JsonProperty("role")] public string Role { get; set; } = "";
        [JsonProperty("payload")] public JObject Payload { get; set; } = new JObject();
        [JsonProperty("status")] public string Status { get; set; } = "";
        [JsonProperty("worker_id")] public string? WorkerId { get; set; }
        [JsonProperty("fencing_token")] public int FencingToken { get; set; }

        public EditBatch ToEditBatch()
        {
            return new EditBatch
            {
                RunId = RunId,
                CandidateId = CandidateId,
                Role = Role,
                Operations = Payload["operations"]?.ToObject<List<EditOperation>>() ?? new List<EditOperation>(),
            };
        }
    }

    public sealed class WorkerLease
    {
        [JsonProperty("worker_id")] public string WorkerId { get; set; } = "";
        [JsonProperty("fencing_token")] public int FencingToken { get; set; }
        [JsonProperty("expires_at")] public DateTime ExpiresAt { get; set; }
    }

    public sealed class WorkerResult
    {
        [JsonProperty("worker_id")] public string WorkerId { get; set; } = "";
        [JsonProperty("fencing_token")] public int FencingToken { get; set; }
        [JsonProperty("idempotency_key")] public string IdempotencyKey { get; set; } = "";
        [JsonProperty("success")] public bool Success { get; set; }
        [JsonProperty("result")] public JObject Result { get; set; } = new JObject();
    }

    public sealed class IssueView
    {
        [JsonProperty("issue_id")] public string IssueId { get; set; } = "";
        [JsonProperty("severity")] public string Severity { get; set; } = "";
        [JsonProperty("status")] public string Status { get; set; } = "";
        [JsonProperty("title")] public string Title { get; set; } = "";
        [JsonProperty("description")] public string Description { get; set; } = "";
        [JsonProperty("sources")] public List<string> Sources { get; set; } = new List<string>();
        [JsonProperty("dependents")] public List<string> Dependents { get; set; } = new List<string>();
    }

    public sealed class RunView
    {
        [JsonProperty("run_id")] public string RunId { get; set; } = "";
        [JsonProperty("status")] public string Status { get; set; } = "";
        [JsonProperty("stage")] public string Stage { get; set; } = "";
        [JsonProperty("state_revision")] public int StateRevision { get; set; }
        [JsonProperty("current_candidate_id")] public string? CurrentCandidateId { get; set; }
        [JsonProperty("open_accuracy_issues")] public int OpenAccuracyIssues { get; set; }
        [JsonProperty("delivery_blockers")] public List<string> DeliveryBlockers { get; set; } = new List<string>();
    }

    public sealed class ArtifactResult
    {
        public string Path { get; set; } = "";
        public string Sha256 { get; set; } = "";
        public int RevisionCount { get; set; }
        public int CommentCount { get; set; }
        public int ExistingRevisionCount { get; set; }
        public List<string> Failures { get; set; } = new List<string>();
    }
}
