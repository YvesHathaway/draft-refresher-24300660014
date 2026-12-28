using System;
using System.Collections.Generic;
using System.IO;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using Newtonsoft.Json.Linq;

namespace DrWordAddIn.Tests
{
    [TestClass]
    public sealed class ValidationTests
    {
        [TestMethod]
        public void UpdatingFileNamePreservesDirectoryAndExtension()
        {
            var result = ArtifactNamer.UpdatingFileName(Path.Combine("deal", "计划说明书.docx"));
            StringAssert.Contains(result, "计划说明书_更新中.docx");
            Assert.IsTrue(ArtifactNamer.IsUpdatingFileName(result));
        }

        [TestMethod]
        public void ValidatorRejectsMissingEvidenceAndDuplicateKeys()
        {
            var batch = new EditBatch
            {
                RunId = "run",
                CandidateId = "candidate",
                Operations = new List<EditOperation>
                {
                    new EditOperation { Target = "old", Evidence = "", Operation = "replace", IdempotencyKey = "same" },
                    new EditOperation { Target = "old-2", Evidence = "source", Operation = "replace", IdempotencyKey = "same" },
                },
            };
            var errors = EditBatchValidator.Validate(batch);
            Assert.IsTrue(errors.Exists(error => error.Contains("evidence")));
            Assert.IsTrue(errors.Exists(error => error.Contains("duplicate idempotency_key")));
        }

        [TestMethod]
        public void ValidatorAcceptsTableOperationWithEvidence()
        {
            var batch = new EditBatch
            {
                RunId = "run",
                CandidateId = "candidate",
                Operations = new List<EditOperation>
                {
                    new EditOperation { Target = "table:1:cell:2:3", Evidence = "source!A1", Operation = "table_update_cell", NewValue = JValue.CreateString("26.43") },
                },
            };
            Assert.AreEqual(0, EditBatchValidator.Validate(batch).Count);
        }
    }

    [TestClass]
    public sealed class LocalArtifactStoreTests
    {
        [TestMethod]
        public void WorkingCopyAndContentAddressedCommitAreRepeatable()
        {
            var root = Path.Combine(Path.GetTempPath(), "dr-tests", Guid.NewGuid().ToString());
            var source = Path.Combine(root, "source.docx");
            Directory.CreateDirectory(root);
            File.WriteAllText(source, "synthetic-document");
            var store = new LocalArtifactStore(Path.Combine(root, "artifacts"));
            var working = store.CreateWorkingCopy(source, "candidate-1");
            Assert.IsTrue(File.Exists(working));
            Assert.AreEqual(working, store.CreateWorkingCopy(source, "candidate-1"));
            var first = store.CommitContentAddressedArtifact(working);
            var second = store.CommitContentAddressedArtifact(working);
            Assert.AreEqual(first, second);
            Assert.AreEqual(LocalArtifactStore.ComputeSha256(working), LocalArtifactStore.ComputeSha256(first));
            Assert.IsTrue(ArtifactNamer.IsUpdatingFileName(first));
        }
    }
}
