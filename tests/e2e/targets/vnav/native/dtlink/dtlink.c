// Creates /proc/device-tree on a kernel booted with ACPI, pointing to a directory that user space fills.
// ArduPilot's Linux HAL reads /proc/device-tree/soc/ranges to find the Raspberry Pi model.
#include <linux/module.h>
#include <linux/proc_fs.h>

static char *target = "/run/vnav-dt";
module_param(target, charp, 0444);

static struct proc_dir_entry *dt_link;

static int __init dtlink_init(void)
{
	dt_link = proc_symlink("device-tree", NULL, target);
	return dt_link ? 0 : -EEXIST;
}

static void __exit dtlink_exit(void)
{
	proc_remove(dt_link);
}

module_init(dtlink_init);
module_exit(dtlink_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("/proc/device-tree link for the virtual Navigator");
