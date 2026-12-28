using System;
using System.Drawing;
using System.Windows.Forms;

namespace DrWordAddIn
{
    public sealed class InputDialog : Form
    {
        private readonly TextBox _textBox;

        private InputDialog(string title, string prompt)
        {
            Text = title;
            Width = 520;
            Height = 170;
            StartPosition = FormStartPosition.CenterParent;
            var label = new Label { Text = prompt, AutoSize = true, Left = 15, Top = 15, MaximumSize = new Size(460, 0) };
            _textBox = new TextBox { Left = 15, Top = 50, Width = 470 };
            var ok = new Button { Text = "确定", DialogResult = DialogResult.OK, Left = 305, Top = 85, Width = 85 };
            var cancel = new Button { Text = "取消", DialogResult = DialogResult.Cancel, Left = 400, Top = 85, Width = 85 };
            Controls.Add(label);
            Controls.Add(_textBox);
            Controls.Add(ok);
            Controls.Add(cancel);
            AcceptButton = ok;
            CancelButton = cancel;
        }

        public static string? Show(string title, string prompt, IWin32Window owner)
        {
            using (var dialog = new InputDialog(title, prompt))
            {
                return dialog.ShowDialog(owner) == DialogResult.OK ? dialog._textBox.Text : null;
            }
        }
    }
}
