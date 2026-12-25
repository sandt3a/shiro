import ghidra.app.decompiler.DecompInterface;
import ghidra.app.script.GhidraScript;
import java.nio.file.Files;
import java.nio.file.Path;

public class ShiroDecompile extends GhidraScript {
    @Override
    public void run() throws Exception {
        var args = getScriptArgs();
        var output = Path.of(args[0]);
        var partial = output.resolveSibling("partial.c");
        var decompiler = new DecompInterface();
        try (var writer = Files.newBufferedWriter(partial)) {
            if (!decompiler.openProgram(currentProgram)) {
                throw new IllegalStateException(decompiler.getLastMessage());
            }
            var functions = currentProgram.getFunctionManager().getFunctions(true);
            while (functions.hasNext()) {
                monitor.checkCancelled();
                var function = functions.next();
                if (args.length > 1 && !function.getName().equals(args[1])) {
                    continue;
                }
                var result = decompiler.decompileFunction(function, 30, monitor);
                if (!result.decompileCompleted() || result.getDecompiledFunction() == null) {
                    throw new IllegalStateException(function.getName() + ": " + result.getErrorMessage());
                }
                writer.write(result.getDecompiledFunction().getC());
                writer.newLine();
            }
        } finally {
            decompiler.dispose();
        }
        if (Files.size(partial) == 0) {
            throw new IllegalArgumentException("No matching functions");
        }
        Files.move(partial, output);
    }
}
