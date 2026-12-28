using System;
using Microsoft.Office.Tools;

namespace DrWordAddIn
{
    public partial class ThisAddIn : Microsoft.Office.Tools.AddInBase
    {
        private TaskPaneControl? _taskPaneControl;
        private CustomTaskPane? _taskPane;
        private ControllerClient? _client;
        private WorkerService? _worker;

        private void ThisAddIn_Startup(object sender, EventArgs e)
        {
            _taskPaneControl = new TaskPaneControl();
            _taskPane = CustomTaskPanes.Add(_taskPaneControl, "DR 底稿更新");
            _taskPane.DockPosition = Microsoft.Office.Core.MsoCTPDockPosition.msoCTPDockPositionRight;
            _taskPane.Width = 460;
            _taskPane.Visible = true;
            var runId = Environment.GetEnvironmentVariable("DR_RUN_ID");
            if (!string.IsNullOrWhiteSpace(runId)) Connect(runId);
        }

        public void Connect(string runId)
        {
            _worker?.Dispose();
            _client?.Dispose();
            var baseUrl = Environment.GetEnvironmentVariable("DR_CONTROLLER_URL") ?? "http://127.0.0.1:8765";
            var token = Environment.GetEnvironmentVariable("DR_API_TOKEN");
            _client = new ControllerClient(baseUrl, token);
            var workerId = Environment.GetEnvironmentVariable("DR_WORKER_ID") ?? Environment.MachineName;
            var actor = Environment.GetEnvironmentVariable("DR_ACTOR") ?? Environment.UserName;
            _worker = new WorkerService(_client, runId, workerId, Environment.MachineName, "0.1.0", OnWorkerCompleted, OnWorkerError);
            System.Threading.Tasks.Task.Run(() => _worker.StartAsync()).GetAwaiter().GetResult();
            _taskPaneControl?.Attach(_client, _worker, runId, actor);
        }

        private void OnWorkerCompleted(ArtifactResult result)
        {
            if (_taskPaneControl == null) return;
            _taskPaneControl.Invoke(new Action(async () => await _taskPaneControl.RefreshStatus()));
        }

        private void OnWorkerError(Exception exception)
        {
            if (_taskPaneControl == null) return;
            _taskPaneControl.Invoke(new Action(() => _taskPaneControl.ShowWorkerError(exception)));
        }

        private void ThisAddIn_Shutdown(object sender, EventArgs e)
        {
            _worker?.Dispose();
            _client?.Dispose();
            _taskPane?.Dispose();
        }

        protected override Microsoft.Office.Core.IRibbonExtensibility CreateRibbonExtensibilityObject()
        {
            return base.CreateRibbonExtensibilityObject();
        }

        private void InternalStartup()
        {
            Startup += ThisAddIn_Startup;
            Shutdown += ThisAddIn_Shutdown;
        }
    }
}
