# Shiro 离线工具箱

在 Shiro 仓库根目录运行。已有本地镜像 `shiro-toolbox:12.2` 时可以直接进入 Bash，退出后容器自动删除。

```sh
scripts/toolbox run
```

容器内可直接使用以下命令。

| 用途 | 命令 |
| --- | --- |
| 文件和二进制信息 | `file`、`readelf`、`objdump`、`strings`、`nm`、`xxd`、`hexdump`、`patchelf` |
| 调试和跟踪 | `gdb`、`gdb-multiarch`、`strace`、`ltrace` |
| 编译和脚本 | `python3` 和标准库、`gcc`（支持 `-m32`）、`g++`、`make`、`nasm`、`javac` |
| 静态反编译 | `decompile`、Ghidra 12.2 的 `analyzeHeadless` |
| 文本和归档 | `fd`、`rg`、`jq`、`less`、`7z`、`unzip`、`xz` |

## 输入和输出

默认不挂载宿主目录。可用 `--input` 选择一个普通文件，容器只读访问 `/input/sample`。下面以自己编译的 Linux 程序 `hello` 为例。

```sh
scripts/toolbox run --input ./hello file /input/sample
scripts/toolbox run --input ./hello decompile /input/sample main > main.c
```

`decompile FILE [FUNCTION]` 将 Ghidra 生成的 C 伪代码写到标准输出，省略函数名会处理识别出的全部函数。每次使用独立临时项目。找不到函数或反编译失败时返回非零状态，诊断写到标准错误。伪代码需要对照原文核实。

启动脚本以非 root 用户运行，禁用容器网络、丢弃全部 capabilities、禁止提权并使用只读根文件系统。`/work` 和 `/tmp` 各有 1 GiB 临时空间，退出后内容丢弃。默认限制为 2 个 CPU、4 GiB 内存和 256 个进程或线程。用宿主端重定向保存报告。

仅用可信程序做动态测试。容器共享宿主内核，未知样本的运行仍需独立隔离虚拟机。工具箱不会自动运行挂载文件，也不会将命令执行权限授予 Shiro 模型。

## 构建和验证

需要 Linux x86-64、Bash、Docker Engine、Buildx、curl 和 sha256sum。首次构建联网安装 Ubuntu 24.04 软件包和 OpenJDK 25，并缓存 [Ghidra 官方发布包](https://github.com/NationalSecurityAgency/ghidra/releases/tag/Ghidra_12.2_build) 到 `${XDG_CACHE_HOME:-$HOME/.cache}/shiro/toolbox`。解压前按 [SHA256SUMS](SHA256SUMS) 校验。构建只使用工具箱目录和下载缓存。

```sh
scripts/toolbox build
scripts/toolbox test
docker image inspect shiro-toolbox:12.2 --format '{{.Id}}'
```

需要自定义 Ubuntu 镜像站时可执行 `SHIRO_APT_MIRROR=http://mirrors.ustc.edu.cn/ubuntu scripts/toolbox build`。Ubuntu 软件包随源更新，做对照实验时记录实际镜像 ID。设置 `SHIRO_TOOLBOX_IMAGE` 可为构建指定标签或在运行时选择本地镜像 ID。

测试只编译内置的 Hello World 程序，检查只读挂载、网络接口、32 位和 64 位编译、二进制信息、断点、两种跟踪结果和 Ghidra 反编译输出。测试无需密钥或题库。
