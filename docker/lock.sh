# Copies, restores and changes of people go one after another: each of them reads this file first.
# The lock belongs to the open file 9 and not to the name of the file. So the system takes it back when the command ends, also
# after kill -9 or a power cut, and there is nothing to delete by hand.
mkdir -p backups
exec 9>>backups/.lock
if command -v flock >/dev/null; then flock -n 9
else perl -e 'use Fcntl ":flock"; open(my $lock, ">>&=", 9) or exit 1; flock($lock, LOCK_EX | LOCK_NB) or exit 1'   # macOS has no flock
fi || { echo "Another copy or restore is running now. Nothing has been changed" >&2; exit 1; }
