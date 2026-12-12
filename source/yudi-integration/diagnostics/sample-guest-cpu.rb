# Read only process names, PIDs and accumulated CPU time. Run in the guest.
interval = 5
duration = Integer(ARGV.fetch(0), 10)
abort "duration out of range" unless (5..1800).cover?(duration)
def now
  Process.clock_gettime(Process::CLOCK_MONOTONIC)
end
def snapshot
  result = {}
  rows = IO.popen(["/bin/ps", "-A", "-o", "pid=,time=,ucomm="], &:read)
  abort "ps failed" unless $?.success?
  rows.each_line do |line|
    pid, total, name = line.split
    next if !name || pid.to_i == Process.pid || name == "ps"
    fields = total.split(":")
    next unless (2..3).cover?(fields.length)
    result[[pid, name]] = fields.reduce(0.0) { |v, f| 60 * v + Float(f) }
  end
  abort "no valid rows" if result.empty?
  result
end
$stdout.sync = true
origin = now
prev = snapshot
t = now
puts "YD_CPU_START wall=#{Time.now.to_f} count=#{prev.size}"
(duration / interval).times do |j|
  sleep [origin + (j+1)*interval - now, 0].max
  curr = snapshot
  stamp = now
  known = curr.keys & prev.keys
  diff = known.map { |k| [(curr[k]-prev[k])*100.0/(stamp-t), k] }
  top = diff.sort.reverse.take(6).map { |pct,(pid,name)| "%s:%s=%.1f" % [pid, name, pct] }
  puts "YD_CPU_TICK #{j+1} wall=#{Time.now.to_f} dt=#{(stamp-t).round(3)} new=#{curr.size-known.size} gone=#{prev.size-known.size} #{top.join(' ')}"
  prev, t = curr, stamp
end
puts "YD_CPU_DONE wall=#{Time.now.to_f}"
