using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace DrWordAddIn
{
    public static class EditBatchValidator
    {
        private static readonly HashSet<string> SupportedOperations = new HashSet<string>(StringComparer.Ordinal)
        {
            "insert", "delete", "replace", "table_insert_column", "table_update_cell",
        };

        public static IReadOnlyList<string> Validate(EditBatch batch)
        {
            var errors = new List<string>();
            if (string.IsNullOrWhiteSpace(batch.RunId)) errors.Add("run_id is required");
            if (string.IsNullOrWhiteSpace(batch.CandidateId)) errors.Add("candidate_id is required");
            for (var index = 0; index < batch.Operations.Count; index++)
            {
                var operation = batch.Operations[index];
                if (string.IsNullOrWhiteSpace(operation.Target)) errors.Add($"operations[{index}].target is required");
                if (string.IsNullOrWhiteSpace(operation.Evidence)) errors.Add($"operations[{index}].evidence is required");
                if (!SupportedOperations.Contains(operation.Operation)) errors.Add($"operations[{index}].operation is unsupported: {operation.Operation}");
                if (string.IsNullOrWhiteSpace(operation.IdempotencyKey)) errors.Add($"operations[{index}].idempotency_key is required");
                if (operation.Operation.StartsWith("table_", StringComparison.Ordinal) && !operation.Target.StartsWith("table:", StringComparison.Ordinal))
                    errors.Add($"operations[{index}].target must identify a table location");
            }
            var duplicateKeys = batch.Operations.GroupBy(item => item.IdempotencyKey).Where(group => group.Count() > 1).Select(group => group.Key);
            foreach (var key in duplicateKeys) errors.Add($"duplicate idempotency_key: {key}");
            return errors;
        }
    }

    public static class ArtifactNamer
    {
        public static string UpdatingFileName(string path)
        {
            var directory = Path.GetDirectoryName(path) ?? "";
            var name = Path.GetFileNameWithoutExtension(path);
            var extension = Path.GetExtension(path);
            return Path.Combine(directory, name + "_更新中" + extension);
        }

        public static bool IsUpdatingFileName(string path)
        {
            return Path.GetFileNameWithoutExtension(path).EndsWith("_更新中", StringComparison.Ordinal);
        }
    }
}
