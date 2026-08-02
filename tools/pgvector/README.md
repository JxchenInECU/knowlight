# pgvector 预编译文件（Win11 / PG16）

本目录含 pgvector 0.8.0 的 Windows 预编译产物，免去重新编译的麻烦。

## 安装方式（二选一）

### 方式 A：用预编译文件（推荐，秒级）

以管理员身份执行：
```cmd
copy "Z:\knowlight\tools\pgvector\prebuilt\vector.dll"            "C:\Program Files\PostgreSQL\16\lib\"
copy "Z:\knowlight\tools\pgvector\prebuilt\vector.control"        "C:\Program Files\PostgreSQL\16\share\extension\"
copy "Z:\knowlight\tools\pgvector\prebuilt\vector--0.8.0.sql"     "C:\Program Files\PostgreSQL\16\share\extension\"
```
然后启用扩展：
```cmd
set PGPASSWORD=graphrag123
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -d graphrag -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

### 方式 B：从源码编译（需要 VS Build Tools）

```cmd
cd %USERPROFILE%\Downloads
tar xzf "Z:\knowlight\tools\pgvector\pgvector-0.8.0.tar.gz"
cd pgvector-0.8.0
call "C:\Program Files (x86)\Microsoft Visual Studio\<版本>\BuildTools\VC\Auxiliary\Build\vcvars64.bat"
set PGROOT=C:\Program Files\PostgreSQL\16
nmake /F Makefile.win
nmake /F Makefile.win install   :: 需要管理员权限
```

## 验证

```cmd
"C:\Program Files\PostgreSQL\16\bin\psql.exe" -U graphrag -d graphrag -c "SELECT extname, extversion FROM pg_extension WHERE name='vector';"
:: 应显示: vector | 0.8.0
```

## 文件说明

| 文件 | 用途 |
|---|---|
| `prebuilt/vector.dll` | 编译好的扩展二进制（275KB，PG16/Win64/MSVC） |
| `prebuilt/vector.control` | 扩展元信息 |
| `prebuilt/vector--0.8.0.sql` | 扩展 DDL |
| `pgvector-0.8.0.tar.gz` | 原始源码（备用编译） |
