using System;
using System.IO;
using System.Security.Cryptography;
using Newtonsoft.Json;

namespace DrWordAddIn
{
    public sealed class LocalArtifactStore
    {
        public LocalArtifactStore(string? root = null)
        {
            Root = root ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "dr", "artifacts");
            Directory.CreateDirectory(Root);
        }

        public string Root { get; }

        public string CreateWorkingCopy(string sourcePath, string candidateId)
        {
            if (!File.Exists(sourcePath)) throw new FileNotFoundException("Source document not found", sourcePath);
            var sourceHash = ComputeSha256(sourcePath);
            var directory = Path.Combine(Root, candidateId, sourceHash);
            Directory.CreateDirectory(directory);
            var destination = ArtifactNamer.UpdatingFileName(Path.Combine(directory, Path.GetFileName(sourcePath)));
            if (File.Exists(destination))
            {
                if (string.Equals(ComputeSha256(destination), sourceHash, StringComparison.OrdinalIgnoreCase)) return destination;
                throw new IOException("The candidate working copy already exists with different content");
            }
            File.Copy(sourcePath, destination, false);
            return destination;
        }

        public string CommitContentAddressedArtifact(string sourcePath)
        {
            var hash = ComputeSha256(sourcePath);
            var directory = Path.Combine(Root, "content", hash.Substring(0, 2), hash);
            Directory.CreateDirectory(directory);
            var destination = Path.Combine(directory, Path.GetFileName(sourcePath));
            if (File.Exists(destination))
            {
                if (string.Equals(ComputeSha256(destination), hash, StringComparison.OrdinalIgnoreCase)) return destination;
                throw new IOException("A content-addressed artifact has different content");
            }
            var temporary = destination + ".tmp";
            File.Copy(sourcePath, temporary, true);
            if (File.Exists(destination)) File.Delete(destination);
            File.Move(temporary, destination);
            return destination;
        }

        public void WriteManifest(string artifactPath, object manifest)
        {
            var path = artifactPath + ".manifest.json";
            var temporary = path + ".tmp";
            File.WriteAllText(temporary, JsonConvert.SerializeObject(manifest, Formatting.Indented));
            if (File.Exists(path)) File.Delete(path);
            File.Move(temporary, path);
        }

        public static string ComputeSha256(string path)
        {
            using (var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
            using (var algorithm = SHA256.Create())
            {
                return BitConverter.ToString(algorithm.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
            }
        }
    }
}
