# 拓竹分件、分色与混色回读

面向 Codex 的通用技能，用于规划手办分件、核对装配，并读取 Bambu Studio 的 3MF / G-code 数据。不是拓竹官方项目。

## 使用

将 [skills/bambu-color-partition](skills/bambu-color-partition) 安装到 Codex 技能目录，在新对话中调用 `$bambu-color-partition`。三个回读脚本使用 Python 标准库；运行脚本并加 `--help` 查看参数。

- `audit_print_groups.py`：对照可编辑工程和切片输出核对打印组件。
- `effective_part_colours.py`：读取工程中零件的实际分配颜色。
- `probe_sublayers.py`：按盘、层高和坐标，检查切片走线中的材料使用。

本仓库不包含人物案例、照片、模型或原始工程。见 [MIT 许可证](LICENSE)。
