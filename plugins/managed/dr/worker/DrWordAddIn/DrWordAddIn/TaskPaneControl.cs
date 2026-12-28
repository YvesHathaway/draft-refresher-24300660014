using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace DrWordAddIn
{
    public sealed class TaskPaneControl : UserControl
    {
        private readonly Label _status = new Label();
        private readonly ListView _issues = new ListView();
        private readonly Button _refresh = new Button();
        private readonly Button _resolve = new Button();
        private readonly Button _reconcile = new Button();
        private readonly Button _rebase = new Button();
        private readonly Button _approve = new Button();
        private readonly HashSet<string> _notified = new HashSet<string>();
        private ControllerClient? _client;
        private WorkerService? _worker;
        private string? _runId;
        private string? _actor;
        private System.Windows.Forms.Timer? _refreshTimer;

        public TaskPaneControl()
        {
            Dock = DockStyle.Fill;
            _status.Dock = DockStyle.Top;
            _status.Height = 100;
            _status.Text = "尚未连接 DR 运行";
            _issues.Dock = DockStyle.Fill;
            _issues.View = View.Details;
            _issues.FullRowSelect = true;
            _issues.Columns.Add("级别", 80);
            _issues.Columns.Add("问题", 260);
            _issues.Columns.Add("状态", 150);
            ConfigureButton(_refresh, "刷新状态", async (_, __) => await RefreshStatus());
            ConfigureButton(_resolve, "解决选中问题", async (_, __) => await ResolveSelected());
            ConfigureButton(_reconcile, "对账恢复", async (_, __) => await Reconcile());
            ConfigureButton(_rebase, "批准选择性重基线", async (_, __) => await Rebase());
            ConfigureButton(_approve, "批准完成并导出", async (_, __) => await ApproveCompletion());
            var buttons = new FlowLayoutPanel { Dock = DockStyle.Bottom, Height = 145, FlowDirection = FlowDirection.LeftToRight };
            buttons.Controls.AddRange(new Control[] { _refresh, _resolve, _reconcile, _rebase, _approve });
            Controls.Add(_issues);
            Controls.Add(buttons);
            Controls.Add(_status);
        }

        public void Attach(ControllerClient client, WorkerService worker, string runId, string actor)
        {
            _client = client;
            _worker = worker;
            _runId = runId;
            _actor = actor;
            _refreshTimer?.Stop();
            _refreshTimer = new System.Windows.Forms.Timer { Interval = 5000 };
            _refreshTimer.Tick += async (_, __) => await RefreshStatus();
            _refreshTimer.Start();
            _ = RefreshStatus();
        }

        public void ShowWorkerError(Exception exception)
        {
            _status.Text = "后台任务错误：" + exception.Message;
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing) _refreshTimer?.Dispose();
            base.Dispose(disposing);
        }

        public async Task RefreshStatus()
        {
            if (_client == null || _runId == null) return;
            try
            {
                var run = await _client.GetRun(_runId);
                var issues = await _client.GetIssues(_runId);
                _status.Text = $"运行：{run.RunId}\n状态：{run.Status} / {run.Stage}\n待解决准确性的问题：{run.OpenAccuracyIssues}";
                _issues.Items.Clear();
                foreach (var issue in issues)
                {
                    var item = new ListViewItem(issue.Severity);
                    item.SubItems.Add(issue.Title);
                    item.SubItems.Add(issue.Status);
                    item.Tag = issue;
                    _issues.Items.Add(item);
                    if (issue.Status != "CLOSED" && issue.Severity != "MINOR" && _notified.Add(issue.IssueId))
                    {
                        MessageBox.Show(this, $"{issue.Title}\n{issue.Description}\n来源：{string.Join("；", issue.Sources)}", "DR 严重数据冲突", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    }
                }
            }
            catch (Exception exception)
            {
                _status.Text = "状态读取失败：" + exception.Message;
            }
        }

        private async Task ResolveSelected()
        {
            if (_client == null || _actor == null || _issues.SelectedItems.Count == 0) return;
            var issue = (IssueView)_issues.SelectedItems[0].Tag;
            var decision = InputDialog.Show("解决数据冲突", $"请确认处理决定：\n{issue.Title}", this);
            if (string.IsNullOrWhiteSpace(decision)) return;
            var evidence = InputDialog.Show("解决数据冲突", "请填写依据或来源说明：", this);
            if (evidence == null) return;
            await _client.ResolveIssue(issue.IssueId, _actor, decision, evidence);
            await RefreshStatus();
        }

        private async Task Reconcile()
        {
            if (_client == null || _runId == null) return;
            var result = await _client.Reconcile(_runId);
            MessageBox.Show(this, result.ToString(), "对账结果", MessageBoxButtons.OK, MessageBoxIcon.Information);
            await RefreshStatus();
        }

        private async Task Rebase()
        {
            if (_client == null || _runId == null || _actor == null) return;
            var sourceKey = InputDialog.Show("选择性重基线", "请输入发生变化的来源标识：", this);
            if (string.IsNullOrWhiteSpace(sourceKey)) return;
            await _client.RequestRebase(_runId, sourceKey, _actor);
            var confirmation = MessageBox.Show(this, "仅受影响的分支将失效，独立成果保留。确认执行重基线？", "确认重基线", MessageBoxButtons.YesNo, MessageBoxIcon.Question);
            if (confirmation != DialogResult.Yes) return;
            await _client.ApproveRebase(_runId, _actor, "用户在 Word 中确认选择性重基线");
            await RefreshStatus();
        }

        private async Task ApproveCompletion()
        {
            if (_client == null || _runId == null || _actor == null) return;
            var run = await _client.GetRun(_runId);
            if (run.OpenAccuracyIssues > 0 || run.DeliveryBlockers.Count > 0)
            {
                MessageBox.Show(this, string.Join("\n", run.DeliveryBlockers), "暂不能最终导出", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            var confirmation = MessageBox.Show(this, "确认当前候选成果全部准确并批准完成？", "最终批准", MessageBoxButtons.YesNo, MessageBoxIcon.Question);
            if (confirmation != DialogResult.Yes) return;
            await _client.ApproveCompletion(_runId, _actor, "用户在 Word 中批准完成");
            if (!string.IsNullOrWhiteSpace(_worker?.LatestArtifactPath))
            {
                var engine = new WordExecutionEngine();
                var directory = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "dr", "exports", _runId);
                engine.ExportFinal(_worker.LatestArtifactPath, directory, false, true);
                engine.ExportFinal(_worker.LatestArtifactPath, directory, true, true);
                MessageBox.Show(this, "已导出修订版和清洁版：\n" + directory, "导出完成", MessageBoxButtons.OK, MessageBoxIcon.Information);
            }
            await RefreshStatus();
        }

        private static void ConfigureButton(Button button, string text, EventHandler handler)
        {
            button.Text = text;
            button.Width = 135;
            button.Height = 28;
            button.Click += handler;
        }
    }
}
