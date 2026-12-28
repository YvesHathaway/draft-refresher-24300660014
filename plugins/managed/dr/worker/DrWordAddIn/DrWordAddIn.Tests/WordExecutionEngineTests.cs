using System;
using System.Collections.Generic;
using System.IO;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using Newtonsoft.Json.Linq;
using Word = Microsoft.Office.Interop.Word;

namespace DrWordAddIn.Tests
{
    [TestClass]
    public sealed class WordExecutionEngineTests
    {
        [TestMethod]
        [TestCategory("WordIntegration")]
        public void NativeRevisionsAndCommentsSurviveTableAndTextUpdates()
        {
            if (Environment.GetEnvironmentVariable("DR_RUN_WORD_TESTS") != "1")
                Assert.Inconclusive("Set DR_RUN_WORD_TESTS=1 on Windows with desktop Microsoft Word to execute this test");

            var root = Path.Combine(Path.GetTempPath(), "dr-word-tests", Guid.NewGuid().ToString());
            Directory.CreateDirectory(root);
            var source = Path.Combine(root, "synthetic.docx");
            Word.Application? application = null;
            Word.Document? document = null;
            try
            {
                application = new Word.Application { Visible = false, DisplayAlerts = Word.WdAlertsLevel.wdAlertsNone };
                document = application.Documents.Add();
                document.Content.Text = "营业收入为1.00万元";
                document.Comments.Add(document.Content, "保留此批注");
                var insertionRange = document.Content;
                insertionRange.Collapse(Word.WdCollapseDirection.wdCollapseEnd);
                var table = document.Tables.Add(insertionRange, 2, 2);
                table.Cell(1, 1).Range.Text = "项目";
                table.Cell(1, 2).Range.Text = "2025年度";
                table.Cell(2, 1).Range.Text = "营业收入";
                table.Cell(2, 2).Range.Text = "100.00";
                document.SaveAs2(source);
                document.Close();
                document = null;

                var batch = new EditBatch
                {
                    RunId = "word-integration-run",
                    CandidateId = "word-integration-candidate",
                    Operations = new List<EditOperation>
                    {
                        new EditOperation { Target = "1.00万元", Evidence = "synthetic!A1", Operation = "replace", NewValue = JValue.CreateString("2.00万元") },
                        new EditOperation { Target = "table:1:cell:2:2", Evidence = "synthetic!B1", Operation = "table_update_cell", NewValue = JValue.CreateString("200.00") },
                    },
                };
                var store = new LocalArtifactStore(Path.Combine(root, "artifacts"));
                var result = new WordExecutionEngine().ApplyBatch(source, batch, store);
                Assert.AreEqual(0, result.Failures.Count, string.Join("; ", result.Failures));
                Assert.IsTrue(File.Exists(result.Path));
                Assert.IsTrue(result.RevisionCount > 0);
                Assert.AreEqual(1, result.CommentCount);
                Assert.AreEqual(LocalArtifactStore.ComputeSha256(result.Path), result.Sha256);
            }
            finally
            {
                if (document != null) document.Close(Word.WdSaveOptions.wdDoNotSaveChanges);
                if (application != null) application.Quit(Word.WdSaveOptions.wdDoNotSaveChanges);
            }
        }
    }
}
