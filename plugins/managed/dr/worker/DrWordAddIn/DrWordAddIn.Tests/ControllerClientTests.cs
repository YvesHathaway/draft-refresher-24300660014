using System;
using System.Net;
using System.Net.Http;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using Newtonsoft.Json.Linq;

namespace DrWordAddIn.Tests
{
    [TestClass]
    public sealed class ControllerClientTests
    {
        [TestMethod]
        public async Task PollUsesFencingTokenAndDeserializesSubmission()
        {
            var handler = new StubHandler((request, _) =>
            {
                Assert.AreEqual(HttpMethod.Post, request.Method);
                StringAssert.Contains(request.RequestUri!.ToString(), "fencing_token=7");
                Assert.AreEqual("secret", request.Headers.GetValues("X-DR-Token").Single());
                var body = new JObject
                {
                    ["submission_id"] = "sub-1",
                    ["run_id"] = "run-1",
                    ["candidate_id"] = "candidate-1",
                    ["idempotency_key"] = "operation-1",
                    ["role"] = "WORD_EXECUTE",
                    ["payload"] = new JObject { ["operations"] = new JArray() },
                    ["status"] = "RUNNING",
                    ["fencing_token"] = 7,
                };
                return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(body.ToString(), Encoding.UTF8, "application/json") };
            });
            using (var client = new ControllerClient("http://controller.test", "secret", handler))
            {
                var submission = await client.Poll("worker-1", 7);
                Assert.IsNotNull(submission);
                Assert.AreEqual("operation-1", submission.IdempotencyKey);
                Assert.AreEqual(0, submission.ToEditBatch().Operations.Count);
            }
        }

        [TestMethod]
        public async Task HttpErrorIncludesControllerDetail()
        {
            var handler = new StubHandler((_, __) => new HttpResponseMessage(HttpStatusCode.Conflict)
            {
                Content = new StringContent("{\"detail\":\"stale revision\"}", Encoding.UTF8, "application/json"),
            });
            using (var client = new ControllerClient("http://controller.test", null, handler))
            {
                await Assert.ThrowsExceptionAsync<ControllerException>(() => client.GetRun("run-1"));
            }
        }
    }

    internal sealed class StubHandler : HttpMessageHandler
    {
        private readonly Func<HttpRequestMessage, CancellationToken, HttpResponseMessage> _handler;
        public StubHandler(Func<HttpRequestMessage, CancellationToken, HttpResponseMessage> handler) { _handler = handler; }
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            return Task.FromResult(_handler(request, cancellationToken));
        }
    }
}
